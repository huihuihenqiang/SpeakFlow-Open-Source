"""Durable lesson state. Wall time runs only after the authorized transport is ready."""

import json
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .core import db, get_facts, get_settings, require_user

router = APIRouter(prefix="/api/attempts", tags=["practice"])
TEMPLATES = Path(__file__).resolve().parent.parent / "prompts" / "live"
STAGES = json.loads((TEMPLATES / "stages.json").read_text())
INSTRUCTIONS = json.loads((TEMPLATES / "actions.json").read_text())
ASSISTANCE = {"request_hint", "opening", "example", "chinese", "captions_on"}
INTERRUPTIONS = {"floor", "prep", "monologue"}


def init_practice(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS practice_attempts(
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, scenario_id TEXT NOT NULL, mode TEXT NOT NULL,
      style TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, ended_at REAL, document TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS practice_owner_date ON practice_attempts(user_id,created_at DESC);
    CREATE TABLE IF NOT EXISTS question_attempts(
      id TEXT PRIMARY KEY, practice_attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
      question_id TEXT NOT NULL, question_text TEXT NOT NULL, attempt_index INTEGER NOT NULL,
      stage TEXT NOT NULL, assistance_used TEXT NOT NULL, created_at REAL NOT NULL,
      UNIQUE(practice_attempt_id,question_id,attempt_index));
    CREATE TABLE IF NOT EXISTS transcript_segments(
      id TEXT PRIMARY KEY, practice_attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
      question_attempt_id TEXT NOT NULL REFERENCES question_attempts(id) ON DELETE CASCADE,
      live_id TEXT NOT NULL, role TEXT NOT NULL, original TEXT NOT NULL, revision TEXT,
      playback TEXT NOT NULL, start_ms INTEGER, end_ms INTEGER, created_at REAL NOT NULL, updated_at REAL NOT NULL);
    CREATE INDEX IF NOT EXISTS transcript_owner_order ON transcript_segments(practice_attempt_id,created_at);
    CREATE TABLE IF NOT EXISTS transcript_events(
      live_id TEXT NOT NULL, event_id TEXT NOT NULL, practice_attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
      segment_id TEXT NOT NULL REFERENCES transcript_segments(id) ON DELETE CASCADE, delta TEXT NOT NULL,
      event_type TEXT NOT NULL, start_ms INTEGER, end_ms INTEGER, playback TEXT NOT NULL, received_at REAL NOT NULL,
      PRIMARY KEY(live_id,event_id));
    CREATE TABLE IF NOT EXISTS transcript_revisions(
      id TEXT PRIMARY KEY, practice_attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
      segment_id TEXT NOT NULL REFERENCES transcript_segments(id) ON DELETE CASCADE, text TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS practice_operations(
      practice_attempt_id TEXT NOT NULL REFERENCES practice_attempts(id) ON DELETE CASCADE,
      operation_id TEXT NOT NULL, action TEXT NOT NULL, stage_version INTEGER NOT NULL, created_at REAL NOT NULL,
      PRIMARY KEY(practice_attempt_id,operation_id));
    """)


def _id():
    return str(uuid.uuid4())


def _owned(conn, uid, aid):
    row = conn.execute(
        "SELECT document FROM practice_attempts WHERE id=? AND user_id=?", (aid, uid)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这次练习")
    return json.loads(row["document"])


def _store(conn, a):
    conn.execute(
        """UPDATE practice_attempts SET status=?,ended_at=?,document=? WHERE id=?""",
        (a["status"], a["ended_at"], json.dumps(a, ensure_ascii=False), a["id"]),
    )


def _writer(conn):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _stage(a):
    return a["plan"][a["stage_index"]][0]


def _duration(a):
    return a["plan"][a["stage_index"]][1]


def _spent(a, now):
    running = 0 if a["clock_since"] is None else max(0, now - a["clock_since"])
    return min(_duration(a), a["stage_spent"] + running)


def _freeze(a, now):
    a["stage_spent"] = _spent(a, now)
    a["clock_since"] = None


def _gate(stage):
    return stage if stage in {"prep", "monologue"} else "open"


def _snapshot(a, *, now=None, changed=False, instruction="", action=""):
    now = time.time() if now is None else now
    spent = _spent(a, now)
    return {
        **{
            k: a[k]
            for k in (
                "id",
                "scenario_id",
                "scenario",
                "mode",
                "style",
                "status",
                "stage_index",
                "gate",
                "transport",
                "version",
                "assisted",
                "interrupted",
                "current_question",
                "question_attempt_id",
                "notes",
                "completion",
                "created_at",
                "ended_at",
                "output_epoch",
                "live_id",
                "retry_count",
                "assistance_count",
                "hint",
                "delivery_uncertain",
            )
        },
        "stage": _stage(a),
        "stage_label": STAGES[_stage(a)][0],
        "remaining_seconds": max(0, _duration(a) - spent),
        "elapsed_seconds": a["prior_elapsed"] + spent,
        "stage_seconds": _duration(a),
        "monologue_seconds": a["stage_times"].get("monologue", 0)
        if _stage(a) != "monologue"
        else spent,
        "input_enabled": a["gate"] != "prep"
        and a["status"] not in {"paused", "finished"},
        "clock_running": a["clock_since"] is not None,
        "deadline": a["clock_since"] + _duration(a) - a["stage_spent"]
        if a["clock_since"] is not None
        else None,
        "review_item_id": (a.get("review") or {}).get("id"),
        "changed": changed,
        "instruction": instruction,
        "action": action,
    }


def state(uid, aid):
    with db() as conn:
        return _snapshot(_owned(conn, uid, aid))


def _seed_question(a):
    scenario = a["scenario"]
    stage = _stage(a)
    for q in scenario.get("questionSeeds", []):
        if q.get("stage", q["id"]) == stage:
            return q["id"], q["questionEn"]
    if stage in {"prep", "monologue"} and scenario.get("cueCard"):
        return "monologue", scenario["cueCard"]["promptEn"]
    if a["stage_index"] == 0:
        return stage, scenario["openerEn"]
    return stage, STAGES[stage][1]


def _question(conn, a, question_id, text, now, assistance="independent"):
    index = conn.execute(
        """SELECT COALESCE(MAX(attempt_index),0)+1 FROM question_attempts
        WHERE practice_attempt_id=? AND question_id=?""",
        (a["id"], question_id),
    ).fetchone()[0]
    qid = _id()
    conn.execute(
        "INSERT INTO question_attempts VALUES(?,?,?,?,?,?,?,?)",
        (qid, a["id"], question_id, text, index, _stage(a), assistance, now),
    )
    a.update(
        question_id=question_id,
        current_question=text,
        question_attempt_id=qid,
        pending_question=None,
        answered=False,
    )


def create_attempt(uid, scenario_id, style=None, minutes=None, review_item_id=None, preparation_revision=None):
    from .learning import get_scenario, stage_plan

    prefs = get_settings(uid)
    scenario = get_scenario(uid, scenario_id)
    if preparation_revision is not None:
        from .preparation import for_live
        if not for_live(uid, scenario, preparation_revision):
            raise HTTPException(409, "素材版本或资料授权已更新，请返回预习页。")
    style = style or scenario["style"]
    minutes = minutes or prefs.get("minutes", 20)
    if style not in {"guided", "mock"} or minutes not in {5, 10, 20}:
        raise HTTPException(422, "请选择有效的训练方式和时长")
    allow = set(scenario.get("allowedProfileFactIds", []))
    curated = scenario["sourceType"] == "curated_practice"
    facts = (
        [
            dict(f)
            for f in get_facts(uid)
            if (f["id"] in allow or curated)
            and f["allowed"]
            and f["confirmed"]
            and f["status"] in {"confirmed", "preliminary"}
        ]
        if scenario["mode"] == "phd"
        else []
    )
    plan = [
        (s["stage"], s["targetSeconds"])
        for s in stage_plan(scenario["mode"], style, minutes)
    ]
    now = time.time()
    a = dict(
        id=_id(),
        user_id=uid,
        scenario_id=scenario_id,
        scenario=scenario,
        style=style,
        mode=scenario["mode"],
        status="ready",
        created_at=now,
        ended_at=None,
        completion="partial",
        gate=_gate(plan[0][0]),
        version=1,
        stage_index=0,
        plan=plan,
        prior_elapsed=0,
        stage_spent=0,
        stage_times={},
        clock_since=None,
        output_epoch=0,
        floor_held=False,
        transport="keep",
        assisted=False,
        interrupted=False,
        retry_count=0,
        assistance_count=0,
        hint=None,
        notes="",
        live_id=None,
        facts=facts,
        preparation_revision=preparation_revision,
        preferences={
            k: prefs.get(k)
            for k in ("level", "intensity", "pace", "accent", "vocabulary")
        },
        delivery_uncertain=False,
        next_instruction="",
        pending_question=None,
        answered=False,
        stages_with_input=[],
    )
    with db() as conn:
        _writer(conn)
        if review_item_id:
            item = conn.execute(
                "SELECT skill,prompt FROM review_items WHERE id=? AND user_id=? AND scenario_id=?",
                (review_item_id, uid, scenario_id),
            ).fetchone()
            if item is None:
                raise HTTPException(404, "找不到与该场景关联的复习任务")
            a["review"] = {"id": review_item_id, **dict(item)}
        conn.execute(
            "INSERT INTO practice_attempts VALUES(?,?,?,?,?,?,?,?,?)",
            (a["id"], uid, scenario_id, a["mode"], style, "ready", now, None, "{}"),
        )
        _question(conn, a, *_seed_question(a), now)
        _store(conn, a)
    return _snapshot(a)


def bind_live(uid, aid, lid):
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if a["status"] == "finished":
            raise HTTPException(409, "这场练习已结束，请从记录中重练")
        if a["live_id"] not in (None, lid):
            raise HTTPException(409, "前一个语音会话仍待关闭")
        if a["live_id"] == lid:
            return _snapshot(a)
        a.update(
            live_id=lid,
            transport="keep",
            clock_since=None,
            status="ready",
            version=a["version"] + 1,
        )
        _store(conn, a)
        return _snapshot(a)


def live_ready(uid, aid, lid, version=None):
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if (
            a["live_id"] != lid
            or a["status"] in {"finished", "paused"}
            or a["transport"] != "keep"
        ):
            return _snapshot(a)
        if a["status"] == "ready" and (version is None or version == a["version"]):
            if a["gate"] in {"prep", "monologue"} and version != a["version"]:
                return _snapshot(a)
            a["status"] = "running"
            a["next_instruction"] = ""
            a["clock_since"] = None if a["gate"] == "hint" else time.time()
            _store(conn, a)
        return _snapshot(a)


def stop_clock(uid, aid, lid, reason="pause", at=None):
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if a["live_id"] == lid and a["transport"] == "keep":
            a["closing_context"] = _context(a)
            now = time.time()
            boundary = now if at is None else min(now, max(a["clock_since"] or 0, at))
            _freeze(a, boundary)
            a.update(
                status="paused",
                transport="close",
                interrupted=True,
                delivery_uncertain=True,
                pending_question=None,
                version=a["version"] + 1,
            )
            _store(conn, a)
        return _snapshot(a)


def live_lost(uid, aid, lid, reason):
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if a["live_id"] != lid:
            return _snapshot(a)
        _freeze(a, time.time())
        a["live_id"] = None
        a["pending_question"] = None
        if a["status"] != "finished":
            rotate = a["transport"] == "rotate" or reason == "rotate"
            a["transport"] = "rotate" if rotate else "close"
            a["status"] = "ready" if rotate else "paused"
            if not rotate:
                a["interrupted"] = True
                a["delivery_uncertain"] = True
        a["version"] += 1
        _store(conn, a)
        return _snapshot(a)


def _rotate(a, now, instruction=""):
    _freeze(a, now)
    a.update(
        transport="rotate",
        status="ready",
        next_instruction=instruction,
        output_epoch=a["output_epoch"] + 1,
        pending_question=None,
    )


def _finish(a, now, natural):
    _freeze(a, now)
    required = {name for name, _ in a["plan"] if name != "prep"}
    full = (
        natural and not a["interrupted"] and required.issubset(a["stages_with_input"])
    )
    if a["mode"] == "ielts" and a["style"] == "mock":
        # A learner can always finish early. Preserve an abbreviated long turn honestly.
        full = (
            full
            and a["stage_times"].get("monologue", 0) >= 60
            and a["prior_elapsed"] + a["stage_spent"] >= 660
        )
    a.update(
        status="finished",
        ended_at=now,
        transport="close",
        completion="complete" if full else "partial",
        pending_question=None,
    )


def _advance(conn, a, now, natural=False):
    old = _stage(a)
    if a["stage_index"] + 1 >= len(a["plan"]):
        _finish(a, now, natural)
        return ""
    _freeze(a, now)
    a["stage_times"][old] = a["stage_spent"]
    a["prior_elapsed"] += a["stage_spent"]
    if not natural and a["style"] == "mock" and old not in {"monologue", "followup"}:
        a["interrupted"] = True
    previous_gate = a["gate"]
    a["stage_index"] += 1
    new = _stage(a)
    a.update(
        stage_spent=0,
        gate=_gate(new),
        hint=None,
        pending_question=None,
        next_instruction="",
    )
    # The cue-card preparation is not a student answer.
    if new != "prep":
        _question(conn, a, *_seed_question(a), now)
    else:
        _, a["current_question"] = _seed_question(a)
    instruction = STAGES[new][1]
    if a.get("floor_held") and a["gate"] == "open":
        a["gate"] = "floor"
        instruction = INSTRUCTIONS["floor"]
    if previous_gate in INTERRUPTIONS and a["gate"] == "open":
        _rotate(a, now, instruction)
    elif new in {"prep", "monologue"}:
        a.update(status="ready", clock_since=None, output_epoch=a["output_epoch"] + 1)
    else:
        a["clock_since"] = now
    return instruction


def tick(uid, aid):
    now = time.time()
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if a["clock_since"] is None or _spent(a, now) < _duration(a):
            return _snapshot(a, now=now)
        old_context = _context(a)
        instruction = _advance(conn, a, now, natural=True)
        if a["transport"] != "keep":
            a["closing_context"] = old_context
        a["version"] += 1
        _store(conn, a)
        return _snapshot(
            a, now=now, changed=True, action="timer", instruction=instruction
        )


def _interrupt_segment(conn, a):
    row = conn.execute(
        """SELECT id, role, playback FROM transcript_segments
        WHERE practice_attempt_id=? AND live_id=? ORDER BY rowid DESC LIMIT 1""",
        (a["id"], a["live_id"]),
    ).fetchone()
    if row and row["role"] == "assistant" and row["playback"] == "playback_uncertain":
        conn.execute(
            "UPDATE transcript_segments SET playback='interrupted' WHERE id=?",
            (row["id"],),
        )


def apply_action(uid, aid, action, operation_id, version, live_id=None):
    now = time.time()
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if conn.execute(
            "SELECT 1 FROM practice_operations WHERE practice_attempt_id=? AND operation_id=?",
            (aid, operation_id),
        ).fetchone():
            return _snapshot(a)
        if a["version"] != version or (live_id is not None and a["live_id"] != live_id):
            raise HTTPException(409, "练习阶段已更新，请刷新后重试")
        if a["status"] == "finished":
            raise HTTPException(409, "练习已结束")
        if a["status"] != "running" and action not in {
            "finish_practice",
            "pause_practice",
            "captions_on",
        }:
            raise HTTPException(409, "等待语音连接就绪后再操作")
        if (
            a["clock_since"] is not None
            and _spent(a, now) >= _duration(a)
            and action not in {"finish_practice", "pause_practice"}
        ):
            raise HTTPException(409, "本阶段计时已到，请等待阶段更新")
        instruction = INSTRUCTIONS.get(action, "")
        old_context = _context(a)
        oldgate = a["gate"]
        if action == "finish_practice":
            _finish(a, now, False)
        elif action == "pause_practice":
            _freeze(a, now)
            a.update(
                status="paused",
                transport="close",
                interrupted=True,
                delivery_uncertain=True,
            )
        elif action == "floor":
            if oldgate != "open":
                raise HTTPException(409, "当前阶段已有话权保护")
            _interrupt_segment(conn, a)
            a.update(
                gate="floor",
                floor_held=True,
                output_epoch=a["output_epoch"] + 1,
                pending_question=None,
            )
        elif action == "release_floor" and oldgate == "floor":
            a.update(gate="open", floor_held=False)
            _rotate(a, now, instruction)
        elif action == "resume_monologue" and oldgate == "hint":
            _interrupt_segment(conn, a)
            a.update(
                gate="monologue",
                status="ready",
                hint=None,
                clock_since=None,
                output_epoch=a["output_epoch"] + 1,
                next_instruction="",
            )
        elif action in {"advance_stage", "monologue_done"}:
            if oldgate == "hint" or (
                action == "monologue_done" and oldgate != "monologue"
            ):
                raise HTTPException(409, "当前阶段不能结束独白")
            if oldgate == "prep":
                raise HTTPException(409, "准备时间结束后自动开始独白")
            instruction = _advance(conn, a, now)
        elif action == "retry_question":
            if oldgate in {"prep", "hint"}:
                raise HTTPException(409, "请回到作答阶段再重说")
            qa = conn.execute(
                "SELECT assistance_used FROM question_attempts WHERE id=?",
                (a["question_attempt_id"],),
            ).fetchone()
            _question(
                conn,
                a,
                a["question_id"],
                a["current_question"],
                now,
                qa["assistance_used"],
            )
            a["retry_count"] += 1
        elif action in ASSISTANCE | {"change_pace", "repeat_question"}:
            if oldgate in {"floor", "prep", "hint"} and action != "captions_on":
                raise HTTPException(409, "请先回到可播放提示的阶段")
            if oldgate == "monologue" and action not in {
                "request_hint",
                "chinese",
                "captions_on",
            }:
                raise HTTPException(409, "独白期间可请求关键词或中文解释")
            if action in ASSISTANCE:
                a.update(assisted=True, assistance_count=a["assistance_count"] + 1)
                conn.execute(
                    """UPDATE question_attempts SET assistance_used=CASE
                    WHEN assistance_used='example' OR ?='example' THEN 'example' ELSE 'assisted' END WHERE id=?""",
                    (action, a["question_attempt_id"]),
                )
            if oldgate == "monologue" and action in {"request_hint", "chinese"}:
                a.update(gate="hint", hint=action)
                _rotate(a, now, instruction)
        else:
            raise HTTPException(422, "此操作不适用于当前练习阶段")
        a["version"] += 1
        if a["transport"] != "keep":
            a["closing_context"] = old_context
        conn.execute(
            "INSERT INTO practice_operations VALUES(?,?,?,?,?)",
            (aid, operation_id, action, version, now),
        )
        _store(conn, a)
        return _snapshot(
            a, now=now, changed=True, instruction=instruction, action=action
        )


def _context(a):
    return {"stage": _stage(a), "gate": a["gate"], "qid": a["question_attempt_id"]}


def ingest(uid, aid, lid, event):
    role = {
        "session.input_transcript.delta": "user",
        "session.output_transcript.delta": "assistant",
    }.get(event.get("type"))
    event_id, delta = event.get("event_id"), event.get("delta")
    if (
        not role
        or not isinstance(delta, str)
        or not isinstance(event_id, str)
        or not event_id
    ):
        return
    now = time.time()
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        if a["live_id"] != lid:
            return
        if conn.execute(
            "SELECT 1 FROM transcript_events WHERE live_id=? AND event_id=?",
            (lid, event_id),
        ).fetchone():
            return
        closing = a["transport"] != "keep" or a["status"] in {"paused", "finished"}
        context = a.get("closing_context", _context(a)) if closing else _context(a)
        gate, qid = context["gate"], context["qid"]
        playback = (
            "captured"
            if role == "user"
            else "not_played"
            if gate in INTERRUPTIONS or closing
            else "playback_uncertain"
        )
        if role == "user" and gate == "prep":
            playback = "input_disabled"
        last = conn.execute(
            """SELECT rowid,* FROM transcript_segments WHERE practice_attempt_id=? AND live_id=?
            ORDER BY rowid DESC LIMIT 1""",
            (aid, lid),
        ).fetchone()
        if (
            role == "user"
            and not closing
            and gate not in {"prep", "hint"}
            and delta.strip()
        ):
            # A coach question followed by actual user speech is a navigation boundary only.
            # A pause in transcription never finishes a turn or a phase.
            if a["pending_question"] and gate == "open":
                question = a["pending_question"]
                if a["answered"]:
                    _question(conn, a, _id(), question, now)
                    qid = a["question_attempt_id"]
                else:
                    a["current_question"] = question
                    conn.execute(
                        "UPDATE question_attempts SET question_text=? WHERE id=?",
                        (question, qid),
                    )
                a["pending_question"] = None
            a["answered"] = True
            if context["stage"] not in a["stages_with_input"]:
                a["stages_with_input"].append(context["stage"])
        if (
            last
            and last["role"] == role
            and last["playback"] == playback
            and last["question_attempt_id"] == qid
            and last["revision"] is None
            and len(last["original"]) < 2400
        ):
            sid = last["id"]
            original = last["original"] + delta
            conn.execute(
                """UPDATE transcript_segments SET original=?,end_ms=COALESCE(?,end_ms),updated_at=?
                WHERE id=?""",
                (original, event.get("end_ms"), now, sid),
            )
        else:
            sid, original = _id(), delta
            conn.execute(
                """INSERT INTO transcript_segments(id,practice_attempt_id,question_attempt_id,live_id,role,
                original,playback,start_ms,end_ms,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sid,
                    aid,
                    qid,
                    lid,
                    role,
                    delta,
                    playback,
                    event.get("start_ms"),
                    event.get("end_ms"),
                    now,
                    now,
                ),
            )
        conn.execute(
            "INSERT INTO transcript_events VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                lid,
                event_id,
                aid,
                sid,
                delta,
                event["type"],
                event.get("start_ms"),
                event.get("end_ms"),
                "generated" if playback == "playback_uncertain" else playback,
                now,
            ),
        )
        if (
            role == "assistant"
            and not closing
            and gate == "open"
            and original.rstrip().endswith(("?", "？"))
        ):
            a["pending_question"] = original.strip()[-900:]
        _store(conn, a)


def _segments(conn, aid):
    return [
        dict(r)
        for r in conn.execute(
            """SELECT *,COALESCE(revision,original) AS text FROM transcript_segments
        WHERE practice_attempt_id=? ORDER BY rowid""",
            (aid,),
        )
    ]


def recent_input(uid, aid, lid, offset_ms=None):
    with db() as conn:
        a = _owned(conn, uid, aid)
        if a["live_id"] != lid or (
            offset_ms is not None
            and (not isinstance(offset_ms, (int, float)) or offset_ms < 0)
        ):
            return ""
        offset_clause, extra = "", []
        if offset_ms is not None:
            offset_clause = " AND end_ms BETWEEN ? AND ?"
            extra = [max(0, offset_ms - 12000), offset_ms]
        rows = conn.execute(
            """SELECT segment_id,delta FROM transcript_events WHERE live_id=? AND practice_attempt_id=?
            AND event_type='session.input_transcript.delta' AND playback='captured' AND received_at>=?"""
            + offset_clause
            + " ORDER BY rowid DESC LIMIT 96",
            (lid, aid, time.time() - 20, *extra),
        ).fetchall()
    if not rows:
        return ""
    latest = rows[0]["segment_id"]
    return "".join(r["delta"] for r in reversed(rows) if r["segment_id"] == latest)[
        -1500:
    ]


def live_history(uid, aid):
    with db() as conn:
        _owned(conn, uid, aid)
        rows = conn.execute(
            """SELECT COALESCE(revision,original) AS text FROM transcript_segments
            WHERE practice_attempt_id=? AND role='user' AND playback='captured' ORDER BY rowid DESC LIMIT 16""",
            (aid,),
        ).fetchall()
        return [
            {"role": "user", "text": r["text"][-1400:]}
            for r in reversed(rows)
            if r["text"].strip()
        ]


def live_opening(uid, aid):
    with db() as conn:
        a = _owned(conn, uid, aid)
    if a["gate"] in INTERRUPTIONS:
        return None
    if a["gate"] == "hint":
        return INSTRUCTIONS.get(a["hint"], INSTRUCTIONS["request_hint"])
    if a["next_instruction"]:
        return a["next_instruction"]
    if a["delivery_uncertain"]:
        return "Briefly invite the learner to resume this question. Their last phrase may need repeating."
    return "Begin now, before the learner speaks. Ask the current question in English, then pause to listen."


def live_instructions(uid, aid):
    with db() as conn:
        a = _owned(conn, uid, aid)
    scenario, p = a["scenario"], a["preferences"]
    # Snapshot immutable source/version and recheck current consent before every new connection.
    now_allowed = {
        f["id"]: f
        for f in get_facts(uid)
        if f["allowed"]
        and f["confirmed"]
        and f["status"] in {"confirmed", "preliminary"}
    }
    facts = [
        {"text": f["text"][:400], "status": f["status"]}
        for f in a["facts"]
        if f["id"] in now_allowed
        and f.get("version") == now_allowed[f["id"]].get("version")
    ][:12]
    payload = {
        "topic": scenario["titleZh"],
        "current_question": a["current_question"],
        "level": p.get("level"),
        "pace": p.get("pace"),
        "accent": "Use the selected voice’s natural regional accent."
        if p.get("accent") == "voice"
        else p.get("accent"),
        "objectives": scenario.get("objectives", [])[:3],
        "terms": (p.get("vocabulary") or [])[:12],
    }
    if a.get("preparation_revision"):
        from .preparation import for_live
        reader = for_live(uid, scenario, a["preparation_revision"])
        if reader:
            payload["speaking_preparation"] = [entry["text"] for entry in reader["items"]]
    if a.get("review"):
        payload["review_focus"] = {k: a["review"][k] for k in ("skill", "prompt")}
    if a["mode"] == "phd":
        payload.update(interview_style=p.get("intensity"), permitted_facts=facts)
    if _stage(a) in {"prep", "monologue", "followup", "part3"}:
        payload["cue_card"] = scenario.get("cueCard")
    pieces = [
        (TEMPLATES / (name + ".txt")).read_text().strip()
        for name in ("base", a["mode"], a["style"])
    ]
    if "speaking_preparation" in payload:
        pieces.append("Use the preparation reader as context. Ask natural, open questions and follow up on the learner's own meaning. Give them opportunities to use the ideas and expressions; do not quiz them line by line, request recitation, or supply an answer for them.")
    pieces.extend([STAGES[_stage(a)][1], json.dumps(payload, ensure_ascii=False)])
    return "\n\n".join(pieces)


def review_context(uid, aid):
    with db() as conn:
        a = _owned(conn, uid, aid)
        segments = [
            s for s in _segments(conn, aid) if s["playback"] != "input_disabled"
        ]
        questions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM question_attempts WHERE practice_attempt_id=? ORDER BY rowid",
                (aid,),
            )
        ]
    return {
        "status": a["status"],
        "complete": a["completion"] == "complete",
        "scenario_id": a["scenario_id"],
        "mode": a["mode"],
        "assisted": a["assisted"],
        "interrupted": a["interrupted"],
        "delivery_uncertain": a["delivery_uncertain"],
        "segments": segments,
        "questions": questions,
    }


class Start(BaseModel):
    scenario_id: str = Field(min_length=1, max_length=180)
    style: Literal["guided", "mock"] | None = None
    minutes: Literal[5, 10, 20] | None = None
    review_item_id: str | None = Field(default=None, max_length=150)
    preparation_revision: int | None = Field(default=None, ge=1)


class Action(BaseModel):
    action: str = Field(max_length=40)
    operation_id: str = Field(min_length=1, max_length=150)
    version: int = Field(ge=1)


class Edited(BaseModel):
    text: str = Field(min_length=1, max_length=4500)


class Notes(BaseModel):
    text: str = Field(max_length=2000)


@router.post("")
def start(body: Start, uid=Depends(require_user)):
    return create_attempt(
        uid, body.scenario_id, body.style, body.minutes, body.review_item_id, body.preparation_revision
    )


@router.get("")
def attempts(uid=Depends(require_user), summary: bool = False):
    with db() as conn:
        if summary:
            rows = conn.execute(
                """SELECT id,mode,status,created_at,
                          json_extract(document,'$.scenario.titleZh') AS title,
                          json_extract(document,'$.assisted') AS assisted,
                          json_extract(document,'$.interrupted') AS interrupted
                   FROM practice_attempts WHERE user_id=? ORDER BY created_at DESC""",
                (uid,),
            )
            return [
                {
                    "id": r["id"],
                    "mode": r["mode"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                    "assisted": bool(r["assisted"]),
                    "interrupted": bool(r["interrupted"]),
                    "scenario": {"titleZh": r["title"]},
                }
                for r in rows
            ]
        rows = conn.execute(
            "SELECT document FROM practice_attempts WHERE user_id=? ORDER BY created_at DESC",
            (uid,),
        )
        return [_snapshot(json.loads(r["document"])) for r in rows]


@router.get("/{aid}")
def detail(aid: str, uid=Depends(require_user)):
    return state(uid, aid)


@router.post("/{aid}/actions")
async def apply(aid: str, body: Action, uid=Depends(require_user)):
    from .live import after_action

    result = apply_action(uid, aid, body.action, body.operation_id, body.version)
    if result["changed"]:
        await after_action(uid, aid, result)
    return result


@router.get("/{aid}/transcript")
def transcript(aid: str, uid=Depends(require_user)):
    with db() as conn:
        _owned(conn, uid, aid)
        return _segments(conn, aid)


@router.patch("/{aid}/transcript/{segment_id}")
def edit(aid: str, segment_id: str, body: Edited, uid=Depends(require_user)):
    if not body.text.strip():
        raise HTTPException(422, "请输入修订后的文字")
    with db() as conn:
        _writer(conn)
        _owned(conn, uid, aid)
        result = conn.execute(
            "UPDATE transcript_segments SET revision=? WHERE id=? AND practice_attempt_id=? AND role='user'",
            (body.text, segment_id, aid),
        )
        if not result.rowcount:
            raise HTTPException(404, "找不到可修订的本人表达")
        conn.execute(
            "INSERT INTO transcript_revisions VALUES(?,?,?,?,?)",
            (_id(), aid, segment_id, body.text, time.time()),
        )
        return dict(
            conn.execute(
                "SELECT *,revision AS text FROM transcript_segments WHERE id=?",
                (segment_id,),
            ).fetchone()
        )


@router.put("/{aid}/notes")
def note(aid: str, body: Notes, uid=Depends(require_user)):
    with db() as conn:
        _writer(conn)
        a = _owned(conn, uid, aid)
        a["notes"] = body.text
        _store(conn, a)
    return {"text": body.text}
