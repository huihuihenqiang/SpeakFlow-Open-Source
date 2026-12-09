"""Explicit, owner-scoped generation of reusable questions and their optional artwork."""

import asyncio
import base64
import binascii
import hashlib
import json
import os
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from openai import APIError, APIStatusError, AsyncOpenAI
from pydantic import Field

from . import learning, live
from .core import db, get_settings, openai_key

router = APIRouter(prefix="/api/custom-topics")
_topic_lock = asyncio.Lock()
_art_lock = asyncio.Lock()


class TopicRequest(learning.Strict):
    scene: Annotated[str, Field(min_length=2, max_length=600)]
    mode: learning.Mode = "everyday"
    style: learning.Style = "guided"


@router.post("")
async def make_topic(body: TopicRequest, uid: learning.Uid, background: BackgroundTasks = None):
    scene = " ".join(body.scene.split())
    if len(scene) < 2:
        raise HTTPException(422, "请描述一下想练习的情景。")
    fingerprint = hashlib.sha256(
        learning.pack([uid, body.mode, body.style, scene.casefold()]).encode()
    ).hexdigest()
    sid = "custom-" + fingerprint[:32]
    async with _topic_lock:
        with db() as c:
            exists = c.execute(
                "SELECT 1 FROM scenarios WHERE id=? AND user_id=?", (sid, uid)
            ).fetchone()
        if exists:
            return learning.get_scenario(uid, sid)
        with learning.generation_job(uid):
            seed = next(seed for seed in learning.SEEDS if seed["mode"] == body.mode)
            prefs = get_settings(uid)
            scenario = learning.template(seed, body.style)
            stages = [q["stage"] for q in scenario["questionSeeds"]]
            draft = await learning.structured(
                uid,
                "planner",
                learning.PlanDraft,
                {
                    "requestedScene": scene,
                    "mode": body.mode,
                    "style": body.style,
                    "stages": stages,
                    "level": prefs["level"],
                    "confirmedOrPreliminaryFacts": [],
                },
                1800,
            )
            try:
                learning.apply_draft(scenario, draft, [])
            except ValueError:
                raise HTTPException(502, "生成的题目不完整，请重新生成。") from None
            scenario.update(
                id=sid, topicId=sid, level=prefs["level"], sourceType="custom_practice"
            )
            for question in scenario["questionSeeds"]:
                question["skill"] = draft.objectiveZh
            with db() as c:
                learning.insert_scenario(c, uid, scenario)
            if background is not None:
                from .preparation import prepare_new_scene
                background.add_task(prepare_new_scene, uid, sid)
            return scenario | {"favorite": False}


def custom_scenario(uid, sid):
    scenario = learning.get_scenario(uid, sid)
    if scenario["sourceType"] != "custom_practice":
        raise HTTPException(404, "找不到自定义题目。")
    return scenario


@router.get("/{sid}/banner")
def read_banner(sid: str, uid: learning.Uid):
    with db() as c:
        row = c.execute(
            "SELECT artwork FROM scenario_banners WHERE user_id=? AND scenario_id=?",
            (uid, sid),
        ).fetchone()
    if not row:
        raise HTTPException(404, "此题暂未生成封面。")
    return Response(row[0], media_type="image/webp")


@router.post("/{sid}/banner")
async def generate_banner(sid: str, uid: learning.Uid):
    async with _art_lock:
        scenario = custom_scenario(uid, sid)
        if scenario.get("bannerUrl"):
            return scenario
        key = openai_key()
        if not key:
            raise HTTPException(503, "请先在「我的」配置 OpenAI API Key。")
        model = os.getenv("IMAGE_MODEL", "gpt-image-2.6-flare")
        prompt = (
            "Create one editorial travel or culture photograph as a full-bleed cover. "
            "Natural light, restrained cinematic color, one recognizable place or object. "
            "No type, text, logos, graphic frames or collages. Use this quoted English-learning "
            "situation only as the photographic subject: "
            + json.dumps(
                [scenario["titleZh"], scenario["openerEn"]], ensure_ascii=False
            )
        )
        with learning.generation_job(uid):
            reservation = live.reserve_image(uid, model)
            try:
                async with AsyncOpenAI(
                    api_key=key, max_retries=0, timeout=120
                ) as client:
                    result = await client.images.generate(
                        model=model,
                        n=1,
                        prompt=prompt,
                        size="1024x1024",
                        quality="low",
                        complexity="low",
                        output_format="webp",
                        output_compression=80,
                    )
            except APIStatusError as exc:
                live.fail_text(
                    uid,
                    reservation,
                    uncertain=exc.status_code >= 500 or exc.status_code == 408,
                )
                raise HTTPException(
                    503,
                    f"配图服务返回 HTTP {exc.status_code}。题目已保存，可使用内置封面。",
                ) from None
            except (APIError, TimeoutError, asyncio.CancelledError) as exc:
                live.fail_text(uid, reservation, uncertain=True)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise HTTPException(
                    503, "配图结果尚未确认，题目已保存，可先开始练习。"
                ) from None
            usage = result.usage
            if usage:
                live.settle_text(
                    uid,
                    reservation,
                    "image-" + reservation,
                    usage.input_tokens,
                    usage.output_tokens,
                )
            else:
                live.fail_text(uid, reservation, uncertain=True)
            try:
                art = base64.b64decode(result.data[0].b64_json, validate=True)
                if len(art) > 5_000_000 or art[:4] != b"RIFF" or art[8:12] != b"WEBP":
                    raise ValueError("invalid webp")
            except (TypeError, IndexError, ValueError, binascii.Error):
                raise HTTPException(
                    502, "未收到有效的封面图片，题目仍可使用。"
                ) from None
            scenario.pop("favorite", None)
            scenario["bannerUrl"] = f"/api/custom-topics/{sid}/banner"
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("INSERT INTO scenario_banners VALUES(?,?,?)", (sid, uid, art))
                c.execute(
                    "UPDATE scenarios SET payload=? WHERE id=? AND user_id=?",
                    (learning.pack(scenario), sid, uid),
                )
            return learning.get_scenario(uid, sid)
