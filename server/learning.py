"""Personal practice plans, immutable scenarios, text-only feedback and spaced review."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from openai import APIError, APIStatusError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .core import db, openai_key, get_facts, get_settings, require_user

ROOT = Path(__file__).resolve().parents[1]
SEEDS = json.loads((ROOT / "data/seeds.json").read_text())
router = APIRouter(prefix="/api")
Mode = Literal["ielts", "phd", "everyday"]
Style = Literal["guided", "mock"]
Short = Annotated[str, Field(min_length=1, max_length=240)]
Line = Annotated[str, Field(min_length=1, max_length=800)]
Uid = Annotated[str, Depends(require_user)]
IELTS_QUESTIONS = ("part1", "monologue", "followup", "part3")
PHD_QUESTIONS = ("intro", "research", "challenge", "questions")
DAILY_QUESTIONS = ("arrival", "request", "clarify", "wrapup")


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def new_id():
    return uuid4().hex


def today(settings):
    return datetime.now(ZoneInfo(settings.get("timezone", "Asia/Shanghai"))).date()


def authorized_facts(uid):
    return [
        f
        for f in get_facts(uid)
        if f["allowed"]
        and f.get("confirmed", False)
        and f["status"] in ("confirmed", "preliminary")
    ]


def stage_plan(mode, style, minutes):
    if mode == "ielts":
        # The prep and long turn retain their real durations even in a five-minute drill.
        total = 750 if style == "mock" else minutes * 60
        follow = 30 if style == "mock" else 20
        discussion = total - 180 - follow
        ids = ["part1", "prep", "monologue", "followup", "part3"]
        durations = [discussion // 2, 60, 120, follow, discussion - discussion // 2]
    elif mode == "everyday":
        total = 360 if style == "mock" else minutes * 60
        ids = DAILY_QUESTIONS
        part = total // 6
        durations = [part, part * 2, part * 2, total - part * 5]
    else:
        total = 720 if style == "mock" else minutes * 60
        ids = PHD_QUESTIONS
        durations = [
            total // 6,
            total // 3,
            total // 3,
            total - total // 6 - 2 * (total // 3),
        ]
    return [
        dict(
            stage=k,
            targetSeconds=v,
            outputPolicy="suppressed" if k in ("prep", "monologue") else "open",
        )
        for k, v in zip(ids, durations)
    ]


def template(seed, style, minutes=20):
    topic, mode, skill = seed["topicId"], seed["mode"], seed["skill"]
    stages = {
        "ielts": IELTS_QUESTIONS,
        "phd": PHD_QUESTIONS,
        "everyday": DAILY_QUESTIONS,
    }[mode]
    questions = seed["questions"]
    return {
        "id": f"seed-{mode}-{topic}-{style}",
        "version": 1,
        "mode": mode,
        "style": style,
        "titleZh": seed["titleZh"],
        "topicId": topic,
        "level": "standard",
        "objectives": [skill],
        "openerEn": questions[0],
        "questionSeeds": [
            dict(id=stage, stage=stage, questionEn=q, skill=skill)
            for stage, q in zip(stages, questions)
        ],
        "followupRules": [
            "Follow one detail from the candidate's actual answer.",
            "Ask one question at a time.",
        ],
        "hintLadder": {
            "keywords": seed["keywords"],
            "openingEn": "One detail I remember is…"
            if mode == "ielts"
            else "Could I ask about…"
            if mode == "everyday"
            else "The question I would start with is…",
        },
        "cueCard": {"promptEn": questions[1], "bulletPointsEn": seed["bullets"]}
        if mode == "ielts"
        else None,
        "stagePlan": stage_plan(mode, style, minutes),
        "allowedProfileFactIds": [],
        "reviewOf": None,
        "sourceType": "curated_practice",
    }


def init_learning(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS learning_jobs(
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL, attempt_id TEXT
    );
    DELETE FROM learning_jobs;
    CREATE TABLE IF NOT EXISTS scenarios(
        id TEXT PRIMARY KEY, user_id TEXT, version INTEGER NOT NULL, mode TEXT NOT NULL,
        style TEXT NOT NULL, topic_id TEXT NOT NULL, payload TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS daily_plans(
        user_id TEXT NOT NULL, cache_key TEXT NOT NULL, day TEXT NOT NULL, mode TEXT NOT NULL,
        revision INTEGER NOT NULL, scenario_id TEXT NOT NULL REFERENCES scenarios(id),
        topic_id TEXT NOT NULL, notice TEXT, PRIMARY KEY(user_id,cache_key,revision)
    );
    CREATE INDEX IF NOT EXISTS plans_by_date ON daily_plans(user_id,mode,day);
    CREATE TABLE IF NOT EXISTS favorite_scenarios(
        user_id TEXT NOT NULL, scenario_id TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
        PRIMARY KEY(user_id,scenario_id)
    );
    CREATE TABLE IF NOT EXISTS feedback(
        attempt_id TEXT PRIMARY KEY REFERENCES practice_attempts(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL, payload TEXT, tries INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS feedback_versions(
        user_id TEXT NOT NULL, attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(attempt_id,version)
    );
    CREATE TABLE IF NOT EXISTS review_items(
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
        scenario_id TEXT NOT NULL REFERENCES scenarios(id), mode TEXT NOT NULL,
        skill TEXT NOT NULL, prompt TEXT NOT NULL, due_date TEXT NOT NULL,
        step INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0
    );
    """)
    for seed in SEEDS:
        for style in ("guided", "mock"):
            data = template(seed, style)
            conn.execute(
                "INSERT OR IGNORE INTO scenarios VALUES(?,NULL,?,?,?,?,?)",
                (data["id"], 1, data["mode"], style, data["topicId"], pack(data)),
            )


def insert_scenario(conn, uid, data):
    conn.execute(
        "INSERT INTO scenarios VALUES(?,?,?,?,?,?,?)",
        (
            data["id"],
            uid,
            data["version"],
            data["mode"],
            data["style"],
            data["topicId"],
            pack(data),
        ),
    )


def get_scenario(uid, scenario_id):
    with db() as conn:
        row = conn.execute(
            """SELECT s.payload, EXISTS(SELECT 1 FROM favorite_scenarios f
                       WHERE f.user_id=? AND f.scenario_id=s.id) favorite FROM scenarios s
                       WHERE s.id=? AND (s.user_id=? OR s.user_id IS NULL)""",
            (uid, scenario_id, uid),
        ).fetchone()
    if not row:
        raise HTTPException(404, "找不到这个场景。")
    result = json.loads(row["payload"]) | {"favorite": bool(row["favorite"])}
    if result["mode"] == "phd" and result["sourceType"] in {"curated_practice", "custom_practice"}:
        # These open questions do not embed private profile material. Use current consent
        # for their reader and the subsequent interview, including existing custom topics.
        result["allowedProfileFactIds"] = [fact["id"] for fact in authorized_facts(uid)]
    return result


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanDraft(Strict):
    titleZh: Short
    objectiveZh: Short
    questionEn: Annotated[list[Short], Field(min_length=4, max_length=4)]
    cueBulletsEn: Annotated[list[Short], Field(max_length=4)]
    keywords: Annotated[list[Short], Field(min_length=2, max_length=3)]
    openingEn: Short | None
    allowedFactIds: Annotated[list[Short], Field(max_length=12)]


class InterviewDraft(Strict):
    choices: Annotated[list[Literal[0, 1, 2]], Field(min_length=3, max_length=3)]
    allowedFactIds: Annotated[list[Short], Field(max_length=12)]


def interview_menu(seed):
    return [
        [
            seed["questions"][1],
            "Which concrete example best explains your approach?",
            "How would you break that question into a first study?",
        ],
        [
            seed["questions"][2],
            "Which finding would make you reconsider your explanation?",
            "What limitation would you mention first, and why?",
        ],
        [
            seed["questions"][3],
            "What would you ask a supervisor about working through such questions?",
            "Which question would help you evaluate how feedback is given in this group?",
        ],
    ]


class Evidence(Strict):
    evidenceId: Short
    original: Line


class Strength(Evidence):
    skill: Literal[
        "coherence", "vocabulary", "grammar", "language", "research_communication"
    ]
    textZh: Line


class Priority(Evidence):
    skill: Literal[
        "coherence", "vocabulary", "grammar", "language", "research_communication"
    ]
    explanationZh: Line
    improvedEn: Line
    retryPromptEn: Line


class ReportDraft(Strict):
    strengths: Annotated[list[Strength], Field(max_length=1)]
    priorities: Annotated[list[Priority], Field(max_length=3)]
    nextObjectiveZh: Short


class Intent(Strict):
    action: Literal[
        "request_hint",
        "retry_question",
        "repeat_question",
        "change_pace",
        "advance_stage",
        "pause_practice",
        "finish_practice",
        "explain_zh",
        "clarify",
    ]


async def structured(uid, kind, schema, payload, max_tokens):
    from .live import reserve_text, settle_text, fail_text

    key = openai_key()
    if not key:
        raise HTTPException(503, "服务器尚未设置 OPENAI_API_KEY。")
    model_env = {"reviewer": "REVIEW_MODEL", "preparation": "PREPARATION_MODEL"}.get(kind, "PLANNER_MODEL")
    model = os.getenv(model_env, "gpt-6-luna")
    prompt = (ROOT / f"prompts/{kind}.txt").read_text()
    body = pack(payload)
    format_schema = schema.model_json_schema()
    size = len((body + prompt + pack(format_schema)).encode()) + 512
    if size > 110_000:
        raise HTTPException(413, "文本材料过长，请缩短个人资料或练习片段。")
    reservation = reserve_text(
        uid, kind, model, max_input_tokens=size, max_output_tokens=max_tokens
    )
    try:
        async with AsyncOpenAI(api_key=key, max_retries=0, timeout=35) as client:
            result = await client.responses.create(
                model=model,
                instructions=prompt,
                input=body,
                store=False,
                max_output_tokens=max_tokens,
                **(
                    {"reasoning": {"effort": "none"}}
                    if model.startswith("gpt-6-luna")
                    else {}
                ),
                text={
                    "format": {
                        "type": "json_schema",
                        "name": schema.__name__,
                        "strict": True,
                        "schema": format_schema,
                    }
                },
            )
    except APIStatusError as e:
        fail_text(
            uid, reservation, uncertain=e.status_code >= 500 or e.status_code == 408
        )
        raise HTTPException(
            503,
            f"文字模型服务返回 HTTP {e.status_code}，请检查模型权限、配额或稍后重试。",
        ) from None
    except (APIError, TimeoutError, asyncio.CancelledError) as e:
        fail_text(uid, reservation, uncertain=True)
        if isinstance(e, asyncio.CancelledError):
            raise
        raise HTTPException(503, "文字模型连接未确认，请稍后重试。") from None
    if result.usage is None:
        fail_text(uid, reservation, uncertain=True)
    else:
        settle_text(
            uid,
            reservation,
            result.id,
            result.usage.input_tokens,
            result.usage.output_tokens,
        )
    if result.status != "completed":
        raise HTTPException(502, "文字模型输出不完整。")
    try:
        return schema.model_validate_json(result.output_text)
    except ValidationError:
        raise HTTPException(502, "文字结果未通过结构校验。") from None


async def recognize_intent(uid, transcript, stage):
    result = await structured(
        uid, "intent", Intent, {"latest": transcript[-2300:], "stage": stage}, 350
    )
    return result.action


def apply_draft(data, draft, facts):
    if not set(draft.allowedFactIds).issubset({f["id"] for f in facts}):
        raise ValueError("unknown fact")
    if data["mode"] == "ielts" and not 2 <= len(draft.cueBulletsEn) <= 4:
        raise ValueError("missing cue")
    data.update(
        titleZh=draft.titleZh,
        openerEn=draft.questionEn[0],
        objectives=[draft.objectiveZh],
        hintLadder={"keywords": draft.keywords, "openingEn": draft.openingEn},
        allowedProfileFactIds=draft.allowedFactIds,
        sourceType="generated_practice",
    )
    for item, question in zip(data["questionSeeds"], draft.questionEn):
        item["questionEn"] = question
    if data["cueCard"]:
        data["cueCard"] = {
            "promptEn": draft.questionEn[1],
            "bulletPointsEn": draft.cueBulletsEn,
        }


def choose_seed(mode, recent_topics, salt):
    candidates = [s for s in SEEDS if s["mode"] == mode]
    unused = [s for s in candidates if s["topicId"] not in recent_topics]
    if not unused:
        # Reuse the least recently seen theme when the whole bank has been visited.
        recent = list(dict.fromkeys(recent_topics))
        unused = [max(candidates, key=lambda s: recent.index(s["topicId"]))]
    return min(
        unused, key=lambda s: hashlib.sha256((salt + s["topicId"]).encode()).digest()
    )


def due_items(uid, mode=None, due=None):
    where = "user_id=? AND done=0"
    values = [uid]
    if mode:
        where += " AND mode=?"
        values.append(mode)
    if due:
        where += " AND due_date<=?"
        values.append(str(due))
    with db() as conn:
        items = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM review_items WHERE {where} ORDER BY due_date,id", values
            )
        ]
        outdated = set()
        for aid in {item["attempt_id"] for item in items}:
            row = conn.execute(
                "SELECT payload FROM feedback WHERE attempt_id=? AND user_id=?",
                (aid, uid),
            ).fetchone()
            if (
                row
                and row["payload"]
                and report_stale(
                    json.loads(row["payload"]), evidence_version(conn, aid)
                )
            ):
                outdated.add(aid)
        return [item for item in items if item["attempt_id"] not in outdated]


# The live supervisor is single process. Locks also coalesce simultaneous tabs' text requests.
_plan_lock = asyncio.Lock()
_review_lock = asyncio.Lock()


@contextmanager
def generation_job(uid, attempt_id=None):
    job_id = new_id()
    with db() as conn:
        conn.execute(
            "INSERT INTO learning_jobs VALUES(?,?,?)", (job_id, uid, attempt_id)
        )
    try:
        yield
    finally:
        with db() as conn:
            conn.execute("DELETE FROM learning_jobs WHERE id=?", (job_id,))


def delete_learning_records(conn, uid, attempt_id=None):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    scope = "user_id=?" if attempt_id is None else "user_id=? AND attempt_id=?"
    args = (uid,) if attempt_id is None else (uid, attempt_id)
    # A single review verifies the attempt again in its final write transaction.
    # If its record is deleted, a late response cannot recreate the report.
    if attempt_id is None and conn.execute(f"SELECT 1 FROM learning_jobs WHERE {scope}", args).fetchone():
        raise HTTPException(409, "场景或复盘正在生成，请在任务结束后删除。")
    for table in ("feedback_versions", "feedback", "review_items"):
        conn.execute(f"DELETE FROM {table} WHERE {scope}", args)
    if attempt_id is None:
        for table in ("favorite_scenarios", "daily_plans", "scenarios"):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))


async def daily_plan(uid, mode, style, minutes, refresh, background=None):
    with generation_job(uid):
        return await _daily_plan(uid, mode, style, minutes, refresh, background)


async def _daily_plan(uid, mode, style, minutes, refresh, background=None):
    if minutes not in (5, 10, 20):
        raise HTTPException(422, "指导时长可选 5、10 或 20 分钟。")
    settings = get_settings(uid)
    day = today(settings)
    facts = authorized_facts(uid) if mode == "phd" else []
    prefs = {
        k: settings.get(k)
        for k in ("level", "intensity", "pace", "accent", "timezone", "profile_version")
    }
    cache_key = hashlib.sha256(
        pack(
            [
                str(day),
                mode,
                style,
                minutes,
                prefs,
                [(f["id"], f["version"]) for f in facts],
            ]
        ).encode()
    ).hexdigest()
    async with _plan_lock:
        with db() as conn:
            row = conn.execute(
                """SELECT * FROM daily_plans WHERE user_id=? AND cache_key=?
                                ORDER BY revision DESC LIMIT 1""",
                (uid, cache_key),
            ).fetchone()
            recent = [
                r[0]
                for r in conn.execute(
                    """SELECT topic_id FROM daily_plans WHERE user_id=? AND mode=?
                   AND day>=? ORDER BY day DESC,rowid DESC""",
                    (uid, mode, str(day - timedelta(days=14))),
                )
            ]
        if row and not refresh:
            return {
                "scenario": get_scenario(uid, row["scenario_id"]),
                "due": due_items(uid, mode, day)[:1],
                "date": str(day),
                "notice": row["notice"],
            }
        revision = row["revision"] + 1 if row else 1
        seed = choose_seed(mode, recent, cache_key + str(revision))
        data = template(seed, style, minutes)
        data.update(
            id=new_id(),
            version=revision,
            level=prefs.get("level") or "standard",
            allowedProfileFactIds=[f["id"] for f in facts],
        )
        notice = None
        due = due_items(uid, mode, day)[:1]
        try:
            inputs = {
                "template": data,
                "confirmedOrPreliminaryFacts": facts[:12],
                "preferences": prefs,
                "targetSkill": due[0]["skill"] if due else seed["skill"],
            }
            if mode == "phd":
                menu = interview_menu(seed)
                plan = await structured(
                    uid, "planner", InterviewDraft, inputs | {"questionMenu": menu}, 600
                )
                if not set(plan.allowedFactIds).issubset({f["id"] for f in facts[:12]}):
                    raise ValueError("unknown fact")
                for q, options, choice in zip(
                    data["questionSeeds"][1:], menu, plan.choices
                ):
                    q["questionEn"] = options[choice]
                data.update(
                    allowedProfileFactIds=plan.allowedFactIds,
                    sourceType="generated_practice",
                )
            else:
                draft = await structured(uid, "planner", PlanDraft, inputs, 1800)
                apply_draft(data, draft, facts[:12])
        except (HTTPException, ValueError) as e:
            explanation = (
                e.detail
                if isinstance(e, HTTPException)
                else "生成内容未通过资料或结构校验。"
            )
            notice = f"今日使用原创模板。{explanation}"
        with db() as conn:
            insert_scenario(conn, uid, data)
            conn.execute(
                "INSERT INTO daily_plans VALUES(?,?,?,?,?,?,?,?)",
                (
                    uid,
                    cache_key,
                    str(day),
                    mode,
                    revision,
                    data["id"],
                    seed["topicId"],
                    notice,
                ),
            )
        if background is not None and not notice:
            from .preparation import prepare_new_scene
            background.add_task(prepare_new_scene, uid, data["id"])
        return {
            "scenario": data | {"favorite": False},
            "due": due,
            "date": str(day),
            "notice": notice,
        }


@router.get("/daily")
async def daily(
    uid: Uid, mode: Mode = "ielts", style: Style = "guided", minutes: int = 20, background: BackgroundTasks = None
):
    return await daily_plan(uid, mode, style, minutes, False, background)


@router.post("/daily/refresh")
async def refresh_daily(
    uid: Uid, mode: Mode = "ielts", style: Style = "guided", minutes: int = 20, background: BackgroundTasks = None
):
    return await daily_plan(uid, mode, style, minutes, True, background)


def catalog_identity(scenario):
    # Practice rebuilds stage timings from the duration chosen when starting.
    # Evidence, profile permissions, provenance and content versions stay distinct.
    lesson = {k: v for k, v in scenario.items() if k not in {"id", "favorite"}}
    lesson["stagePlan"] = [
        {k: v for k, v in stage.items() if k != "targetSeconds"}
        for stage in lesson.get("stagePlan", [])
    ]
    return json.dumps(lesson, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


CATALOG_CARD_FIELDS = frozenset(
    (
        "id", "mode", "style", "topicId", "titleZh", "openerEn", "level",
        "objectives", "cueCard", "sourceType", "version", "favorite", "bannerUrl",
    )
)


@router.get("/scenarios")
def library(
    uid: Uid,
    mode: Mode | None = None,
    style: Style | None = None,
    catalog: bool = False,
    unified: bool = False,
    summary: bool = False,
):
    with db() as conn:
        rows = conn.execute(
            """SELECT s.payload, EXISTS(SELECT 1 FROM favorite_scenarios f WHERE f.user_id=?
                AND f.scenario_id=s.id) favorite FROM scenarios s WHERE (s.user_id IS NULL OR s.user_id=?)
                AND (? IS NULL OR s.mode=?) AND (? IS NULL OR s.style=? OR
                (? AND (s.user_id=? OR EXISTS(SELECT 1 FROM favorite_scenarios f
                WHERE f.user_id=? AND f.scenario_id=s.id))))
                ORDER BY favorite DESC,s.user_id IS NULL,s.rowid DESC""",
            (uid, uid, mode, mode, style, style, unified, uid, uid),
        ).fetchall()
    scenarios = [
        json.loads(r["payload"]) | {"favorite": bool(r["favorite"])} for r in rows
    ]
    if catalog:
        # The query already puts a saved copy first, then the most recent personal copy.
        grouped = {}
        for scenario in scenarios:
            identity = scenario | {"style": "guided"} if unified else scenario
            grouped.setdefault(catalog_identity(identity), scenario)
        scenarios = list(grouped.values())
    if summary:
        return [{key: value for key, value in card.items() if key in CATALOG_CARD_FIELDS} for card in scenarios]
    return scenarios


@router.get("/scenarios/{scenario_id}")
def read_scenario(scenario_id: str, uid: Uid):
    return get_scenario(uid, scenario_id)


class Favorite(Strict):
    favorite: bool


@router.post("/scenarios/{scenario_id}/favorite")
def favorite(scenario_id: str, body: Favorite, uid: Uid, catalog: bool = False):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT payload FROM scenarios WHERE id=? AND (user_id=? OR user_id IS NULL)",
            (scenario_id, uid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "找不到这个场景。")
        if body.favorite:
            conn.execute(
                "INSERT OR IGNORE INTO favorite_scenarios VALUES(?,?)",
                (uid, scenario_id),
            )
        else:
            remove = {scenario_id}
            if catalog:
                scenario = json.loads(row["payload"])
                identity = catalog_identity(scenario)
                saved = conn.execute(
                    """SELECT s.id, s.payload FROM scenarios s JOIN favorite_scenarios f
                    ON f.scenario_id=s.id WHERE f.user_id=? AND (s.user_id=? OR s.user_id IS NULL)
                    AND s.mode=? AND s.style=?""",
                    (uid, uid, scenario["mode"], scenario["style"]),
                )
                remove.update(
                    r["id"]
                    for r in saved
                    if catalog_identity(json.loads(r["payload"])) == identity
                )
            conn.executemany(
                "DELETE FROM favorite_scenarios WHERE user_id=? AND scenario_id=?",
                ((uid, sid) for sid in remove),
            )
    return {"favorite": body.favorite}


def check_review(draft, context, segments):
    indexed = {s["id"]: s["text"] for s in segments if s["role"] == "user"}
    valid_skills = (
        {"coherence", "vocabulary", "grammar"}
        if context["mode"] in {"ielts", "everyday"}
        else {"language", "research_communication"}
    )
    for item in [*draft.strengths, *draft.priorities]:
        assessment = item.textZh if isinstance(item, Strength) else item.explanationZh
        if re.search(
            r"发音[评分得准]|音素|语调得分|口音得分|重音得分|band\s*[:：]?\s*[0-9]|雅思.{0,8}[0-9](?:\.[05])?\s*分",
            assessment,
            re.I,
        ):
            raise HTTPException(502, "文字复盘包含缺少证据的语音或考试评分。")
        if (
            item.skill not in valid_skills
            or item.evidenceId not in indexed
            or not item.original.strip()
            or item.original not in indexed[item.evidenceId]
        ):
            raise HTTPException(502, "复盘引用未通过逐字核对，请稍后重试。")
    if not draft.strengths and not draft.priorities:
        raise HTTPException(422, "材料不足以支持具体反馈。")

    def expand(item):
        out = item.model_dump(exclude={"evidenceId"})
        return out | {
            "evidenceSegmentIds": [item.evidenceId],
            "evidenceType": "transcript",
        }

    return {
        "attemptId": context["attempt_id"],
        "status": "complete" if context.get("complete") else "partial",
        "assisted": context.get("assisted", False),
        "interrupted": bool(context.get("interrupted")),
        "deliveryUncertain": bool(context.get("delivery_uncertain")),
        "strengths": [expand(i) for i in draft.strengths],
        "priorities": [expand(i) for i in draft.priorities],
        "pronunciation": {
            "assessed": False,
            "basis": "本次未评估发音",
            "observations": [],
        },
        "nextPractice": {
            "objective": draft.nextObjectiveZh,
            "scenarioId": context["scenario_id"],
        },
        "evidenceVersion": "本次报告引用生成时保存的原句。",
    }


def evidence_version(conn, aid):
    row = conn.execute(
        """SELECT
        (SELECT COALESCE(MAX(rowid),0) FROM transcript_revisions WHERE practice_attempt_id=?) edits,
        (SELECT COALESCE(MAX(rowid),0) FROM transcript_events WHERE practice_attempt_id=?
          AND event_type='session.input_transcript.delta' AND playback='captured') captured""",
        (aid, aid),
    ).fetchone()
    return dict(row)


def report_stale(report, version):
    saved = report.get("transcriptVersion")
    # Older reports have no ingestion cursor; signal any corrections conservatively.
    return saved != version if saved is not None else bool(version["edits"])


def get_feedback(uid, attempt_id):
    from .practice import review_context

    context = review_context(uid, attempt_id)
    with db() as conn:
        row = conn.execute(
            "SELECT payload FROM feedback WHERE attempt_id=? AND user_id=?",
            (attempt_id, uid),
        ).fetchone()
        if not row or not row["payload"]:
            return None
        report = json.loads(row["payload"])
        return report | {
            "evidenceChanged": report_stale(report, evidence_version(conn, attempt_id)),
            "interrupted": bool(context.get("interrupted")),
            "deliveryUncertain": bool(context.get("delivery_uncertain")),
        }


@router.get("/attempts/{attempt_id}/answers")
def answer_history(attempt_id: str, uid: Uid):
    from .practice import review_context

    context = review_context(uid, attempt_id)
    grouped = {}
    for part in context["segments"]:
        if part["role"] == "user" and part["text"].strip():
            grouped.setdefault(part["question_attempt_id"], []).append(part["text"])
    answers = [
        {
            "question": q["question_text"],
            "index": q["attempt_index"],
            "stage": q["stage"],
            "condition": q["assistance_used"],
            "text": " ".join(grouped[q["id"]]),
        }
        for q in context["questions"]
        if q["id"] in grouped
    ]
    with db() as conn:
        rows = conn.execute(
            """SELECT id,created_at,document FROM practice_attempts
            WHERE user_id=? AND scenario_id=? AND id<>? ORDER BY created_at DESC""",
            (uid, context["scenario_id"], attempt_id),
        ).fetchall()
        lease = conn.execute(
            """SELECT status,final_usage FROM live_sessions WHERE user_id=? AND attempt_id=?
                    ORDER BY created_at DESC LIMIT 1""",
            (uid, attempt_id),
        ).fetchone()
    close_status = None
    if lease:
        if lease["status"] in {"closing", "unconfirmed"} or (
            context["status"] == "finished"
            and lease["status"] in {"creating", "active"}
        ):
            close_status = "pending"
        elif lease["status"] == "expired_unconfirmed":
            close_status = "expired"
        elif lease["status"] == "closed" and not lease["final_usage"]:
            close_status = "estimated"
        else:
            close_status = "settled"
    related = []
    for row in rows:
        a = json.loads(row["document"])
        related.append(
            {
                k: a[k]
                for k in (
                    "id",
                    "style",
                    "created_at",
                    "status",
                    "completion",
                    "assisted",
                    "interrupted",
                )
            }
        )
    return {"answers": answers, "related": related, "closeStatus": close_status,
            "liveLeaseActive": bool(lease and lease["status"] in {"creating","active","closing","unconfirmed"})}


@router.get("/attempts/{attempt_id}/feedback")
def read_feedback(attempt_id: str, uid: Uid):
    return get_feedback(uid, attempt_id)


@router.post("/attempts/{attempt_id}/feedback")
async def generate_feedback(attempt_id: str, uid: Uid, use_corrections: bool = False):
    with generation_job(uid, attempt_id):
        return await _generate_feedback(attempt_id, uid, use_corrections)


async def _generate_feedback(attempt_id, uid, use_corrections):
    from .practice import review_context

    async with _review_lock:
        existing = get_feedback(uid, attempt_id)
        if existing and not (existing["evidenceChanged"] and use_corrections):
            return existing
        with db() as conn:
            source_version = evidence_version(conn, attempt_id)
        context = review_context(uid, attempt_id)
        if context["status"] != "finished":
            raise HTTPException(409, "结束整场练习后可以生成复盘。")
        selected = []
        size = 0
        # Preserve complete excerpts and references within a bounded request.
        for s in context["segments"]:
            if s["role"] == "user" and s["text"].strip():
                excerpt = {
                    "id": s["id"],
                    "role": "user",
                    "text": s["text"][:2800],
                    "question_attempt_id": s.get("question_attempt_id"),
                }
                if size + len(pack(excerpt).encode()) > 30000:
                    break
                selected.append(excerpt)
                size += len(pack(excerpt).encode())
        if not selected:
            raise HTTPException(422, "没有可引用的用户表达，无法生成复盘。")
        if not openai_key():
            raise HTTPException(503, "服务器尚未设置 OPENAI_API_KEY。练习已保留。")
        with db() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO feedback(attempt_id,user_id) VALUES(?,?)",
                (attempt_id, uid),
            )
            updated = conn.execute(
                "UPDATE feedback SET tries=tries+1 WHERE attempt_id=? AND user_id=? AND tries<3",
                (attempt_id, uid),
            ).rowcount
        if not updated:
            raise HTTPException(429, "本场复盘已达三次尝试上限，原始练习仍可查看。")
        try:
            draft = await structured(
                uid,
                "reviewer",
                ReportDraft,
                {
                    "mode": context["mode"],
                    "assisted": context.get("assisted"),
                    "questionAttempts": context.get("questions", [])[:100],
                    "candidateExcerpts": selected,
                },
                2600,
            )
        except HTTPException as exc:
            if exc.status_code in {402, 413}:
                # A local admission rejection did not dispatch a model request.
                with db() as conn:
                    conn.execute(
                        "UPDATE feedback SET tries=tries-1 WHERE attempt_id=? AND user_id=?",
                        (attempt_id, uid),
                    )
            raise
        result = check_review(draft, dict(context, attempt_id=attempt_id), selected)
        result.update(
            version=(existing or {}).get("version", 1 if existing else 0) + 1,
            transcriptVersion=source_version,
            evidenceChanged=False,
        )
        settings = get_settings(uid)
        intervals = settings.get("interval_days", [1, 3, 7])
        due = str(today(settings) + timedelta(days=intervals[0]))
        with db() as conn:
            # Deletion or a transcript revision during the request invalidates its evidence.
            conn.execute("BEGIN IMMEDIATE")
            fresh = review_context(uid, attempt_id)
            check_review(draft, dict(fresh, attempt_id=attempt_id), fresh["segments"])
            if source_version != evidence_version(conn, attempt_id):
                raise HTTPException(409, "生成期间转录有更新，请再试一次。")
            if existing:
                conn.execute(
                    """INSERT INTO feedback_versions VALUES(?,?,?,?)""",
                    (uid, attempt_id, existing.get("version", 1), pack(existing)),
                )
            conn.execute(
                "UPDATE feedback SET payload=?,tries=0 WHERE attempt_id=? AND user_id=?",
                (pack(result), attempt_id, uid),
            )
            # Keep review progress on cards whose task survived the evidence correction.
            previous = list(
                conn.execute(
                    "SELECT * FROM review_items WHERE attempt_id=? AND user_id=?",
                    (attempt_id, uid),
                )
            )
            for item in result["priorities"]:
                match = next(
                    (
                        r
                        for r in previous
                        if r["skill"] == item["skill"]
                        and r["prompt"] == item["retryPromptEn"]
                    ),
                    None,
                )
                if match:
                    previous.remove(match)
                else:
                    conn.execute(
                        "INSERT INTO review_items VALUES(?,?,?,?,?,?,?,?,0,0)",
                        (
                            new_id(),
                            uid,
                            attempt_id,
                            context["scenario_id"],
                            context["mode"],
                            item["skill"],
                            item["retryPromptEn"],
                            due,
                        ),
                    )
            for retired in previous:
                conn.execute(
                    "UPDATE review_items SET done=1 WHERE id=? AND user_id=?",
                    (retired["id"], uid),
                )
        return result


@router.get("/attempts/{attempt_id}/feedback.md")
def download_report(attempt_id: str, uid: Uid):
    result = get_feedback(uid, attempt_id)
    if not result:
        raise HTTPException(404, "尚无可导出的复盘。")
    rows = [
        "# 口语练习复盘",
        "",
        f"练习编号 {attempt_id} · 报告版本 {result.get('version', 1)}",
        "",
        *(
            ["转录已更新。以下原句及建议来自生成报告时的文字。", ""]
            if result.get("evidenceChanged")
            else []
        ),
        "练习曾中断" if result.get("interrupted") else "未记录中断",
        "",
        "完成状态 " + ("完整" if result["status"] == "complete" else "部分"),
        "",
        "使用过辅助" if result["assisted"] else "未记录辅助",
        "",
        "## 做得好的地方",
        "",
    ]
    for item in result["strengths"]:
        rows.extend(
            [
                item["textZh"],
                "",
                "> " + item["original"],
                "",
                "证据 " + ", ".join(item["evidenceSegmentIds"]),
                "",
            ]
        )
    rows.extend(["## 下次练习", ""])
    for item in result["priorities"]:
        rows.extend(
            [
                f"### {item['skill']}",
                "",
                "原句",
                "",
                "> " + item["original"],
                "",
                item["explanationZh"],
                "",
                item["improvedEn"],
                "",
                item["retryPromptEn"],
                "",
                "证据 " + ", ".join(item["evidenceSegmentIds"]),
                "",
            ]
        )
    rows.extend(
        [result["pronunciation"]["basis"], "", result["nextPractice"]["objective"], ""]
    )
    return PlainTextResponse(
        "\n".join(rows),
        media_type="text/markdown",
        headers={
            "Content-Disposition": f'attachment; filename="speakflow-{attempt_id}.md"'
        },
    )


@router.get("/reviews")
def queue(uid: Uid):
    return due_items(uid)


def review_item(conn, uid, item_id):
    row = conn.execute(
        "SELECT * FROM review_items WHERE id=? AND user_id=?", (item_id, uid)
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到这张复习卡。")
    return dict(row)


@router.post("/reviews/{item_id}/complete")
def complete_review(item_id: str, uid: Uid):
    settings = get_settings(uid)
    day = today(settings)
    gaps = settings.get("interval_days", [1, 3, 7])
    with db() as conn:
        item = review_item(conn, uid, item_id)
        if item["done"] or item["due_date"] > str(day):
            return item
        step = item["step"] + 1
        done = step >= len(gaps)
        due = str(day if done else day + timedelta(days=gaps[step]))
        conn.execute(
            "UPDATE review_items SET step=?,due_date=?,done=? WHERE id=? AND user_id=? AND step=?",
            (step, due, int(done), item_id, uid, item["step"]),
        )
        return review_item(conn, uid, item_id)


@router.post("/reviews/{item_id}/transfer")
def transfer_review(item_id: str, uid: Uid):
    with db() as conn:
        item = review_item(conn, uid, item_id)
    old = get_scenario(uid, item["scenario_id"])
    nonce = new_id()
    seed = choose_seed(old["mode"], [old["topicId"]], nonce)
    data = template(seed, old["style"])
    data.update(
        id=nonce, reviewOf=item["id"], objectives=[item["skill"], *data["objectives"]]
    )
    data["followupRules"].insert(
        0, "Practise this same skill in the new topic: " + item["skill"]
    )
    with db() as conn:
        insert_scenario(conn, uid, data)
    return data | {"favorite": False}
