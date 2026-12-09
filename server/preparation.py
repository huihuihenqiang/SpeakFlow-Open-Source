"""Owner-scoped, immutable editions of a scenario's speaking preparation reader."""

import asyncio
import hashlib
import json
import logging
from typing import Annotated, Literal
from weakref import WeakValueDictionary

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import Field

from . import learning, speech
from .core import db, openai_key

router = APIRouter(prefix="/api/preparations")
_locks = WeakValueDictionary()


class Reader(learning.Strict):
    phrases: Annotated[list[learning.Short], Field(min_length=5, max_length=5)]
    sentences: Annotated[list[learning.Line], Field(min_length=5, max_length=5)]
    passages: Annotated[list[learning.Line], Field(min_length=3, max_length=3)]


class Generate(learning.Strict):
    previous_revision: int | None = Field(default=None, ge=1)


class AudioRequest(learning.Strict):
    revision: int = Field(ge=1)
    index: int = Field(ge=0, le=12)
    accent: Literal["us", "uk"] = "us"


def permitted_facts(uid, scene):
    if scene["mode"] != "phd":
        return []
    allowed = set(scene.get("allowedProfileFactIds", []))
    return [
        {"id": f["id"], "version": f["version"], "status": f["status"], "text": f["text"]}
        for f in learning.authorized_facts(uid)
        if scene["sourceType"] == "curated_practice" or f["id"] in allowed
    ][:12]


def signature(facts):
    refs = sorted((f["id"], f["version"]) for f in facts)
    return hashlib.sha256(learning.pack(refs).encode()).hexdigest()


def edition(uid, sid, sig, revision=None):
    sql = "SELECT revision, items FROM preparations WHERE user_id=? AND scenario_id=? AND fact_signature=?"
    args = [uid, sid, sig]
    if revision is not None:
        sql += " AND revision=?"
        args.append(revision)
    with db() as conn:
        row = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", args).fetchone()
    return {"revision": row["revision"], "items": json.loads(row["items"])} if row else None


def for_live(uid, scene, revision):
    sig = signature(permitted_facts(uid, scene))
    return edition(uid, scene["id"], sig, revision)


def reader_view(uid, scene, reader):
    if reader:
        # Keep the original study audio default so existing verified American clips remain reusable.
        ready = speech.verified_indices(uid,[item["text"] for item in reader["items"]],"us")
        reader = reader | {"verifiedAudio":ready}
    return {"scenario":scene,"preparation":reader}


@router.get("/{sid}")
def read(sid: str, uid: learning.Uid):
    scene = learning.get_scenario(uid, sid)
    return reader_view(uid, scene, edition(uid, sid, signature(permitted_facts(uid, scene))))


@router.post("/{sid}")
async def generate(sid: str, body: Generate, uid: learning.Uid):
    lock = _locks.setdefault((uid, sid), asyncio.Lock())
    async with lock:
        scene = learning.get_scenario(uid, sid)
        facts = permitted_facts(uid, scene)
        sig = signature(facts)
        existing = edition(uid, sid, sig)
        if existing and body.previous_revision != existing["revision"]:
            return reader_view(uid, scene, existing)
        with learning.generation_job(uid):
            payload = {k: scene.get(k) for k in ("mode", "titleZh", "level", "openerEn", "questionSeeds", "cueCard")}
            payload["permittedFacts"] = facts
            draft = await learning.structured(uid, "preparation", Reader, payload, 2200)
            items = [{"kind": kind, "text": text.strip()}
                     for kind, section in (("phrase", draft.phrases), ("sentence", draft.sentences), ("passage", draft.passages))
                     for text in section]
            if any(not item["text"] for item in items):
                raise HTTPException(502, "素材含有空白内容，请重试。")
            if signature(permitted_facts(uid, scene)) != sig:
                raise HTTPException(409, "面试资料在生成时发生变化，请重新生成。")
            with db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                rev = conn.execute("SELECT COALESCE(MAX(revision),0)+1 FROM preparations WHERE user_id=? AND scenario_id=?",
                                   (uid, sid)).fetchone()[0]
                conn.execute("INSERT INTO preparations VALUES(?,?,?,?,?)",
                             (uid, sid, rev, sig, learning.pack(items)))
            return reader_view(uid, scene, {"revision": rev,"items":items})


async def prepare_new_scene(uid, sid):
    if openai_key():
        try:
            await generate(sid, Generate(), uid)
        except HTTPException as exc:
            # The scenario remains usable. A visit to the reader can retry.
            logging.getLogger(__name__).info("Preparation deferred (HTTP %s)", exc.status_code)


async def render_item(sid: str, body: AudioRequest, uid: str):
    scene = learning.get_scenario(uid, sid)
    reader = for_live(uid, scene, body.revision)
    if not reader:
        raise HTTPException(404, "此版本素材已不可用，请重新打开。")
    clip = await speech.render(uid, reader["items"][body.index]["text"], accent=body.accent)
    if not for_live(uid, scene, body.revision):
        raise HTTPException(409, "朗读生成期间资料授权已改变，请重新打开素材。")
    return clip


@router.post("/{sid}/audio")
async def audio(sid: str, body: AudioRequest, uid: learning.Uid):
    clip = await render_item(sid, body, uid)
    return {"url": "/api/speech/" + clip.id + ".wav", "duration": clip.duration, "voice": clip.voice}


@router.post("/{sid}/audio.wav")
async def audio_bytes(sid: str, body: AudioRequest, uid: learning.Uid):
    clip = await render_item(sid, body, uid)
    return Response(clip.wav, media_type="audio/wav",headers={"Cache-Control":"private, no-store"})


@router.get("/{sid}/revisions/{revision}/audio/{index}.wav")
def cached_audio(sid: str, revision: Annotated[int,Path(ge=1)], index: Annotated[int,Path(ge=0,le=12)], uid: learning.Uid):
    scene = learning.get_scenario(uid,sid)
    reader = for_live(uid,scene,revision)
    if not reader:
        raise HTTPException(404,"此版本素材已不可用。")
    ident, *_ = speech.clip_spec(uid,reader["items"][index]["text"])
    return speech.audio(ident,uid)

