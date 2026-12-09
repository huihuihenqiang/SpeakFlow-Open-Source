"""Single-user authentication, preferences, and SQLite connection handling."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parents[1]
OWNER = "owner"
COOKIE = "sf_session"
Voice = Literal[
    "vesper",
    "halo",
    "meridian",
    "gleam",
    "pearl",
    "quartz",
    "ripple",
    "willow",
    "stone",
    "beacon",
    "delta",
    "cinder",
]
VOICES = list(get_args(Voice))
router = APIRouter()


def db_path():
    return Path(os.environ.get("DATABASE_PATH", str(ROOT / "storage" / "speakflow.db")))


def _key_file():
    database = db_path()
    return database.parent / (database.name + ".private") / "openai-key"


def key_source():
    if _key_file().is_file():
        return "saved"
    return "environment" if os.getenv("OPENAI_API_KEY", "").strip() else "none"


def openai_key():
    try:
        return _key_file().read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return os.getenv("OPENAI_API_KEY", "").strip()


def save_openai_key(value):
    path = _key_file()
    if value is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Same-directory rename lets in-flight readers see either complete version.
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as file:
            file.write(value)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def db():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_core(c):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS settings(user_id TEXT PRIMARY KEY, document TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS profile_facts(
            user_id TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
            document TEXT NOT NULL, PRIMARY KEY(user_id,id,version));
        CREATE TABLE IF NOT EXISTS device_pairing(digest TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS login_throttle(bucket TEXT PRIMARY KEY,started REAL NOT NULL,count INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS migrations(version INTEGER PRIMARY KEY, applied TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
    c.execute("INSERT OR IGNORE INTO migrations(version) VALUES (1)")


def defaults():
    return {
        "budget_usd": 60.0,
        "cycle_day": 1,
        "timezone": "Asia/Shanghai",
        "minutes": 20,
        "accent": "voice",
        "pace": "normal",
        "voice": os.getenv("LIVE_VOICE", "vesper"),
        "captions": "both",
        "interval_days": [1, 3, 7],
        "intensity": "standard",
        "level": "standard",
        "vocabulary": [],
        "profile_version": 1,
    }


def get_settings(user_id):
    with db() as c:
        row = c.execute(
            "SELECT document FROM settings WHERE user_id=?", (user_id,)
        ).fetchone()
    result = defaults() | (json.loads(row[0]) if row else {})
    result["billing_day"] = result["cycle_day"]
    return result


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Preferences(Strict):
    budget_usd: float | None = Field(None, ge=0, le=100000, allow_inf_nan=False)
    cycle_day: int | None = Field(None, ge=1, le=31)
    timezone: str | None = Field(None, max_length=80)
    minutes: Literal[5, 10, 20] | None = None
    accent: Literal["voice", "british", "american"] | None = None
    pace: Literal["slow", "normal", "brisk"] | None = None
    captions: Literal["off", "ai", "both"] | None = None
    voice: Voice | None = None
    interval_days: list[int] | None = Field(None, min_length=1, max_length=12)
    intensity: Literal["friendly", "standard", "probing"] | None = None
    level: Literal["foundation", "standard", "challenge"] | None = None
    vocabulary: list[str] | None = Field(None, max_length=100)

    @model_validator(mode="after")
    def check(self):
        if self.timezone is not None:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("时区名称无效")
        if self.interval_days is not None and any(
            not 1 <= v <= 365 for v in self.interval_days
        ):
            raise ValueError("复练间隔应在 1–365 天内")
        if self.vocabulary is not None and any(
            not s.strip() or len(s) > 100 for s in self.vocabulary
        ):
            raise ValueError("每个词条需要 1–100 个字符")
        return self


def update_settings(c, uid, values):
    row = c.execute("SELECT document FROM settings WHERE user_id=?", (uid,)).fetchone()
    current = defaults() | (json.loads(row[0]) if row else {})
    current.update(values)
    c.execute(
        "INSERT OR REPLACE INTO settings VALUES(?,?)",
        (uid, json.dumps(current, ensure_ascii=False)),
    )


def _password():
    return os.environ.get("APP_PASSWORD", "")


def _login_ready():
    return len(_password()) >= 12


def _token_key(token):
    return hmac.new(_password().encode(), token.encode(), hashlib.sha256).hexdigest()


def _user(request):
    token = request.cookies.get(COOKIE, "")
    if not _login_ready() or not token or len(token) > 160:
        return None
    with db() as c:
        row = c.execute(
            "SELECT user_id FROM sessions WHERE token_hash=? AND expires>?",
            (_token_key(token), time.time()),
        ).fetchone()
    return row[0] if row else None


def require_user(request: Request):
    uid = _user(request)
    if not uid:
        raise HTTPException(401, "请登录后继续")
    return uid


@router.get("/api/me")
def me(request: Request, preferences: bool = False):
    uid = _user(request)
    authenticated = bool(uid)
    return {
        "authenticated": authenticated,
        **({"settings": get_settings(uid)} if uid and preferences else {}),
        "configured": authenticated and key_source() != "none",
        "login_configured": _login_ready(),
        "live_model": os.getenv("LIVE_MODEL", "gpt-live-1.1"),
        "voices": VOICES,
        "voice_samples": {
            v: f"/samples/{v}.wav"
            for v in VOICES
            if (ROOT / "web" / "samples" / f"{v}.wav").is_file()
        },
    }


class Credentials(Strict):
    password: str = Field(max_length=1024)


@router.post("/api/login")
def login(data: Credentials, request: Request, response: Response):
    if not _login_ready():
        raise HTTPException(503, "服务端需要设置至少 12 个字符的 APP_PASSWORD")
    now = time.time()
    peer = request.client.host if request.client else "local"
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM login_throttle WHERE started<?", (now - 300,))
        for bucket, limit in [(peer, 12), ("all-logins", 60)]:
            row = c.execute(
                "SELECT count FROM login_throttle WHERE bucket=?", (bucket,)
            ).fetchone()
            if row and row[0] >= limit:
                raise HTTPException(
                    429,
                    "登录尝试过多，请在五分钟后重试",
                    headers={"Retry-After": "300"},
                )
        passed = secrets.compare_digest(data.password.encode(), _password().encode())
        paired = (
            c.execute(
                "DELETE FROM device_pairing WHERE digest=? AND expires>?",
                (_token_key(data.password), now),
            ).rowcount
            == 1
        )
        passed = passed or paired
        lifetime = (365 if paired else 7) * 86400
        if passed:
            token = secrets.token_urlsafe(36)
            c.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            c.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (_token_key(token), OWNER, now + lifetime),
            )
            c.execute("DELETE FROM login_throttle WHERE bucket=?", (peer,))
        else:
            for bucket in [peer, "all-logins"]:
                c.execute(
                    "INSERT INTO login_throttle VALUES(?,?,1) ON CONFLICT(bucket) DO UPDATE SET count=count+1",
                    (bucket, now),
                )
    if not passed:
        raise HTTPException(401, "密码不正确")
    response.set_cookie(
        COOKIE,
        token,
        max_age=lifetime,
        httponly=True,
        secure=os.getenv("CODEX_PRIVATE_PREVIEW") == "1"
        or os.getenv("COOKIE_SECURE", "true").lower() != "false",
        samesite="none" if os.getenv("CODEX_PRIVATE_PREVIEW") == "1" else "strict",
        path="/",
    )
    if os.getenv("CODEX_PRIVATE_PREVIEW") == "1":
        response.headers["set-cookie"] += "; Partitioned"
    return {"authenticated": True}


@router.post("/api/logout")
async def logout(
    request: Request, response: Response, uid: str = Depends(require_user)
):
    from . import live

    await live.close_for_logout(uid)
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE token_hash=?",
            (_token_key(request.cookies[COOKIE]),),
        )
    preview = os.getenv("CODEX_PRIVATE_PREVIEW") == "1"
    response.delete_cookie(
        COOKIE, path="/", secure=preview, samesite="none" if preview else "strict"
    )
    if preview:
        response.headers["set-cookie"] += "; Partitioned"
    response.headers["Clear-Site-Data"] = '"cache", "storage"'
    return {"authenticated": False}


@router.get("/api/settings")
def settings_route(uid: str = Depends(require_user)):
    return get_settings(uid)


@router.patch("/api/settings")
def update_prefs(data: Preferences, uid: str = Depends(require_user)):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        update_settings(c, uid, data.model_dump(exclude_none=True))
    return get_settings(uid)


class CreditSnapshot(Strict):
    amount_usd: float | None = Field(ge=0, le=1_000_000_000, allow_inf_nan=False)


@router.put("/api/account-credit")
def save_credit_snapshot(data: CreditSnapshot, uid: str = Depends(require_user)):
    snapshot = (
        {"amount_usd": data.amount_usd, "checked_at": int(time.time())}
        if data.amount_usd is not None
        else None
    )
    from .live import recorded_cost

    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if snapshot:
            snapshot["baseline_cost_usd"] = recorded_cost(c, uid)
        update_settings(c, uid, {"credit_snapshot": snapshot, "credit_reference": None})
    return {"credit_snapshot": snapshot, "credit_reference": None}


class Fact(Strict):
    id: str | None = Field(None, max_length=80)
    text: str = Field(min_length=1, max_length=3000)
    source: str = Field(default="本人提供", min_length=1, max_length=300)
    status: Literal["draft", "confirmed", "preliminary"] = "draft"
    allowed: bool = False
    version: int | None = None
    confirmed: bool | None = None


class Facts(Strict):
    facts: list[Fact] = Field(max_length=100)


def _write_fact(c, uid, fid, doc, version):
    c.execute(
        "INSERT INTO profile_facts VALUES(?,?,?,?)",
        (uid, fid, version, json.dumps(doc, ensure_ascii=False)),
    )


def _facts(c, uid):
    rows = c.execute(
        """SELECT a.* FROM profile_facts a JOIN (
        SELECT id,MAX(version) AS version FROM profile_facts WHERE user_id=? GROUP BY id
    ) b ON a.id=b.id AND a.version=b.version WHERE a.user_id=? ORDER BY a.rowid""",
        (uid, uid),
    )
    out = []
    for r in rows:
        doc = json.loads(r["document"])
        if not doc.get("deleted"):
            out.append(
                doc
                | {
                    "id": r["id"],
                    "version": r["version"],
                    "confirmed": doc["status"] != "draft",
                }
            )
    return out


def get_facts(uid):
    with db() as c:
        return _facts(c, uid)


@router.get("/api/facts")
def read_facts(uid: str = Depends(require_user)):
    return get_facts(uid)


@router.put("/api/facts")
def replace_facts(data: Facts, uid: str = Depends(require_user)):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        old = {f["id"]: f for f in _facts(c, uid)}
        seen = set()
        changed = False
        for f in data.facts:
            fid = f.id or uuid.uuid4().hex
            if fid in seen or (f.id and fid not in old):
                raise HTTPException(409, "资料已变更，请重新载入")
            prev = old.get(fid, {})
            if f.version is not None and f.version != prev.get("version"):
                raise HTTPException(409, "资料版本已更新，请重新载入")
            seen.add(fid)
            doc = f.model_dump(include={"text", "source", "status", "allowed"})
            doc["allowed"] = doc["allowed"] and f.status != "draft"
            if any(doc[k] != prev.get(k) for k in doc):
                _write_fact(c, uid, fid, doc, prev.get("version", 0) + 1)
                changed = True
        for fid in old.keys() - seen:
            _write_fact(c, uid, fid, {"deleted": True}, old[fid]["version"] + 1)
            changed = True
        if changed:
            update_settings(
                c, uid, {"profile_version": get_settings(uid)["profile_version"] + 1}
            )
    return get_facts(uid)
