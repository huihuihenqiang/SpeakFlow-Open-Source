"""SpeakFlow's same-origin ASGI application. Run exactly one worker per database."""

import asyncio
import json
import os
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, SecretStr
from starlette.middleware.gzip import GZipMiddleware

from . import core, custom_topics, dictionary, learning, live, podcast, practice, preparation, speech
from .core import ROOT, db, require_user


@asynccontextmanager
async def lifespan(app):
    # Both startup recovery and runtime control operate on this one database.
    from .database import initialize

    initialize()
    await live.startup()
    try:
        yield
    finally:
        await podcast.shutdown()
        await live.shutdown()


app = FastAPI(
    title="SpeakFlow",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(GZipMiddleware, minimum_size=1500)
for module in (core, custom_topics, learning, practice, live, dictionary, preparation, podcast, speech):
    app.include_router(module.router)


# All requests share one event loop in this single-worker service. Keep expensive
# explicit creations bounded separately from heartbeats, close and cached reads.
_creation_windows = {}


def _creation_limit(request):
    path = request.url.path
    if request.method != "POST":
        return False
    if path == "/api/live":
        group, limit = "connect", 40
    elif (
        path == "/api/custom-topics"
        or path.startswith("/api/custom-topics/")
        or path == "/api/daily/refresh"
        or path.endswith("/feedback")
    ):
        group, limit = "text", 15
    else:
        return False
    uid = core._user(request)
    if uid is None:
        return False
    window = _creation_windows.setdefault((uid, group), deque())
    now = time.monotonic()
    while window and window[0] <= now - 60:
        window.popleft()
    if len(window) >= limit:
        return True
    window.append(now)
    return False


@app.middleware("http")
async def protect(request: Request, call_next):
    is_api = request.url.path.startswith("/api/")
    if is_api and request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        public = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
        if origin:
            parts = urlsplit(origin)
            valid = (
                (origin == public)
                if public
                else (
                    parts.scheme in ("https", "http")
                    and parts.netloc == request.headers.get("host")
                    and not parts.path
                )
            )
            if (
                os.getenv("CODEX_PRIVATE_PREVIEW") == "1"
                and origin == "http://localhost:3000"
                and request.headers.get("host") == "localhost:3000"
            ):
                valid = True
            if not valid or origin == "null":
                return JSONResponse({"detail": "请求来源不匹配"}, 403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "请求来源不匹配"}, 403)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > 1024 * 1024:
            return JSONResponse({"detail": "请求内容太大"}, 413)
        ct = request.headers.get("content-type", "").split(";")[0]
        if ct in ("application/x-www-form-urlencoded", "multipart/form-data"):
            return JSONResponse({"detail": "请使用应用内的 JSON 接口"}, 415)
    if _creation_limit(request):
        return JSONResponse(
            {"detail": "操作较频繁，请稍后再试"}, 429, headers={"Retry-After": "60"}
        )
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = (
        "microphone=(self), camera=(), geolocation=()"
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; "
        "worker-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
    )
    if os.getenv("CODEX_PRIVATE_PREVIEW") == "1":
        response.headers["Content-Security-Policy"] += (
            " https://chatgpt.com https://*.chatgpt.com https://preview.chatgpt.site"
        )
    if is_api:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
    if request.url.path in ("/", "/index.html", "/sw.js"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Do not echo submitted passwords, SDP or pasted profile facts on validation failure.
    return JSONResponse(
        {
            "detail": "输入格式无效，请检查填写内容",
            "fields": [str(e["loc"][-1]) for e in exc.errors()],
        },
        422,
    )


class ProjectKey(core.Strict):
    key: SecretStr


@app.get("/api/openai-key")
def credential_status(uid: str = Depends(require_user)):
    source = core.key_source()
    return {"source": source, "configured": source != "none"}


def change_project_key(request, uid, secret):
    origin = request.headers.get("origin", "")
    host = urlsplit(origin).hostname
    public = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
    https = origin.startswith("https://") and (
        request.url.scheme == "https" or origin == public
    )
    if not (
        https
        or (origin.startswith("http://") and host in {"localhost", "127.0.0.1", "::1"})
    ):
        raise HTTPException(403, "请在 HTTPS 页面或本机地址管理 API Key。")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        live.assert_deletable(conn, uid)
        if conn.execute(
            "SELECT 1 FROM learning_jobs WHERE user_id=?", (uid,)
        ).fetchone():
            raise HTTPException(409, "场景或复盘正在生成，请稍后修改 API Key。")
        core.save_openai_key(secret)
    return credential_status(uid)


@app.put("/api/openai-key")
def set_project_key(
    data: ProjectKey, request: Request, uid: str = Depends(require_user)
):
    value = data.key.get_secret_value().strip()
    if not re.fullmatch(r"sk-[A-Za-z0-9_\-]{16,1021}", value):
        raise HTTPException(422, "请输入完整的 OpenAI 项目 API Key，以 sk- 开头。")
    return change_project_key(request, uid, value)


@app.delete("/api/openai-key")
def remove_project_key(request: Request, uid: str = Depends(require_user)):
    return change_project_key(request, uid, None)


@app.get("/healthz")
def health():
    with db() as c:
        c.execute("SELECT version FROM migrations LIMIT 1").fetchone()
    return {"status": "ok"}


def _owned_tables(c):
    # Export only explicitly selected domain tables. Security tokens and throttling
    # records have their own lifecycle and are never part of the user's dataset.
    return [
        r[0]
        for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        if r[0]
        not in {
            "sessions",
            "login_throttle",
            "migrations",
            "sqlite_sequence",
            "scenario_banners",
            "speech_clips",
            "podcast_audio",
        }
    ]


def _columns(c, table):
    return {r["name"] for r in c.execute(f'PRAGMA table_info("{table}")')}


def _export_rows(c, table, uid):
    columns = _columns(c, table)
    if table == "scenarios":
        rows = c.execute(
            "SELECT * FROM scenarios WHERE user_id=? OR user_id IS NULL", (uid,)
        )
    elif "user_id" in columns:
        rows = c.execute(f'SELECT * FROM "{table}" WHERE user_id=?', (uid,))
    elif "practice_attempt_id" in columns:
        rows = c.execute(
            f'SELECT * FROM "{table}" WHERE practice_attempt_id IN (SELECT id FROM practice_attempts WHERE user_id=?)',
            (uid,),
        )
    else:
        return []
    result = []
    for row in rows:
        record = dict(row)
        for key, val in list(record.items()):
            if isinstance(val, str) and val[:1] in ("[", "{"):
                try:
                    record[key] = json.loads(val)
                except ValueError:
                    pass
        result.append(record)
    return result


@app.get("/api/export")
def export_records(uid: str = Depends(require_user)):
    with db() as c:
        c.execute("BEGIN")  # One consistent snapshot across all tables.
        data = {table: _export_rows(c, table, uid) for table in _owned_tables(c)}
    return JSONResponse(
        {"format": "speakflow-records-v1", "data": data},
        headers={
            "Content-Disposition": 'attachment; filename="speakflow-records.json"'
        },
    )


class Erase(BaseModel):
    confirm: str


@app.delete("/api/records")
def erase_all(data: Erase, uid: str = Depends(require_user)):
    if data.confirm != "DELETE":
        raise HTTPException(422, "请输入 DELETE 确认删除")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        live.assert_deletable(c, uid)
        podcast.erase_podcasts(c, uid)
        speech.erase_speech(c, uid)
        c.execute("DELETE FROM preparations WHERE user_id=?", (uid,))
        learning.delete_learning_records(c, uid)
        live.delete_live_records(c, uid)
        for table in ("practice_attempts", "settings", "profile_facts"):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
    return {"deleted": True}


async def _remove_attempt(uid: str, attempt_id: str, *, from_history: bool):
    # Keep unresolved upstream leases available to the watchdog and final usage
    # listener. The transaction also prevents late transcripts from reappearing.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        exists = c.execute("SELECT 1 FROM practice_attempts WHERE user_id=? AND id=?",
                           (uid, attempt_id)).fetchone()
        if from_history and not exists:
            raise HTTPException(404, "找不到这次练习")
        learning.delete_learning_records(c, uid, attempt_id)
        closing = c.execute(
            f"""UPDATE live_sessions SET status='closing', reason='discard'
                WHERE user_id=? AND attempt_id=? AND status IN {live.ACTIVE}""",
            (uid, attempt_id),
        ).rowcount
        if from_history and not closing:
            live.delete_live_records(c, uid, attempt_id)
        c.execute("DELETE FROM practice_attempts WHERE user_id=? AND id=?", (uid, attempt_id))
    if closing:
        outcome = await asyncio.shield(live.close_attempt(uid, attempt_id, "discard"))
        return {"deleted": True, "session_status": outcome["status"]}
    return {"deleted": True, "session_status": "closed"}


@app.post("/api/attempts/{attempt_id}/discard")
async def discard_attempt(attempt_id: str, uid: str = Depends(require_user)):
    return await _remove_attempt(uid, attempt_id, from_history=False)


@app.delete("/api/attempts/{attempt_id}")
async def erase_attempt(attempt_id: str, uid: str = Depends(require_user)):
    return await _remove_attempt(uid, attempt_id, from_history=True)


@app.get("/api/attempts/{aid}/markdown")
def markdown_alias(aid: str, uid: str = Depends(require_user)):
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote

    return RedirectResponse(
        "/api/attempts/" + quote(aid, safe="") + "/feedback.md", 307
    )


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
