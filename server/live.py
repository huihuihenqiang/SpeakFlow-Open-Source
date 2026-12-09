"""Persistent, single-worker supervisor for browser WebRTC calls and text reservations."""

import asyncio
import calendar
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import live_provider as provider
from .core import db, openai_key, get_settings, require_user

router = APIRouter()
log = logging.getLogger(__name__)
ACTIVE = "('creating','active','closing','unconfirmed')"
PRICE_SOURCE = "https://developers.openai.com/api/docs/pricing"
PRICE_DATE = os.getenv("PRICE_UPDATED", "2026-12-07")


def amount(key, default, minimum=0):
    value = float(os.getenv(key, str(default)))
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"Invalid setting {key}")
    return value


def init_live(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS live_sessions (
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, attempt_id TEXT NOT NULL,
      provider_id TEXT, status TEXT NOT NULL, reason TEXT, final_reason TEXT,
      created_at REAL NOT NULL, heartbeat_at REAL NOT NULL, ready_at REAL,
      closed_at REAL, final_usage INTEGER NOT NULL DEFAULT 0, cycle_end REAL NOT NULL, max_seconds INTEGER NOT NULL,
      seconds REAL, active_seconds REAL, paused_seconds REAL, snapshot_at REAL,
      active_rate REAL NOT NULL, standby_rate REAL NOT NULL, price_date TEXT NOT NULL,
      model TEXT NOT NULL, reconciled_usd REAL, provider_expires_at REAL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS live_user_lease ON live_sessions(user_id)
      WHERE status IN ('creating','active','closing','unconfirmed');
    CREATE TABLE IF NOT EXISTS usage_ledger (
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL,
      model TEXT NOT NULL, created_at REAL NOT NULL, status TEXT NOT NULL,
      reserved_usd REAL NOT NULL, cost_usd REAL NOT NULL DEFAULT 0,
      input_rate REAL NOT NULL, output_rate REAL NOT NULL, price_date TEXT NOT NULL,
      response_id TEXT UNIQUE, input_tokens INTEGER, output_tokens INTEGER
    );
    CREATE TABLE IF NOT EXISTS usage_archive (
      id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, created_at REAL NOT NULL,
      cost_usd REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS live_session_events (
      user_id TEXT NOT NULL, live_id TEXT NOT NULL REFERENCES live_sessions(id) ON DELETE CASCADE,
      event_id TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(live_id,event_id)
    );
    CREATE TABLE IF NOT EXISTS delegation_tasks (
      user_id TEXT NOT NULL, live_id TEXT NOT NULL REFERENCES live_sessions(id) ON DELETE CASCADE,
      delegation_id TEXT NOT NULL, version INTEGER NOT NULL,
      status TEXT NOT NULL, PRIMARY KEY(live_id,delegation_id)
    );
    """)
    columns = {row[1] for row in c.execute("PRAGMA table_info(live_sessions)")}
    for name, declaration in (
        ("final_usage", "INTEGER NOT NULL DEFAULT 0"),
        ("reconciled_usd", "REAL"),
        ("provider_expires_at", "REAL"),
    ):
        if name not in columns:
            c.execute(f"ALTER TABLE live_sessions ADD COLUMN {name} {declaration}")


def cycle_bounds(now, settings):
    zone = ZoneInfo(settings.get("timezone", "Asia/Shanghai"))
    today = datetime.fromtimestamp(now, zone)
    day = min(
        31, max(1, int(settings.get("cycle_day", settings.get("billing_day", 1))))
    )

    def boundary(delta):
        absolute = today.year * 12 + today.month - 1 + delta
        year, month0 = divmod(absolute, 12)
        month = month0 + 1
        return datetime(
            year, month, min(day, calendar.monthrange(year, month)[1]), tzinfo=zone
        )

    offset = -1 if today < boundary(0) else 0
    return boundary(offset), boundary(offset + 1)


def _voice_cost(row):
    if row["status"] == "expired_unconfirmed":
        # The server-declared lifetime has elapsed, but the final bill is unknown.
        duration_bound = max(15, row["provider_expires_at"] - row["created_at"])
        return max(row["seconds"] or 0, duration_bound) * row["active_rate"] / 60
    if row["status"] == "reconciled":
        return row["reconciled_usd"]
    if row["status"] == "rejected":
        return 0.0
    active, standby = row["active_seconds"], row["paused_seconds"]
    if active is not None and standby is not None:
        return (active * row["active_rate"] + standby * row["standby_rate"]) / 60
    # Where no active/standby split is available, estimate at the active rate.
    # The cumulative provider counter already contains prepaid time.
    seconds = row["seconds"] if row["seconds"] is not None else 15
    return seconds * row["active_rate"] / 60


def recorded_cost(c, uid, since=0):
    # Deleting an attempt moves its settled cost to usage_archive.
    total = sum(
        c.execute(
            f"SELECT COALESCE(SUM(cost_usd),0) FROM {table} WHERE user_id=? AND created_at>=?",
            (uid, since),
        ).fetchone()[0]
        for table in ("usage_archive", "usage_ledger")
    )
    return total + sum(
        _voice_cost(row)
        for row in c.execute(
            "SELECT * FROM live_sessions WHERE user_id=? AND created_at>=?",
            (uid, since),
        )
    )


def estimated_credit(c, uid, settings):
    snapshot = settings.get("credit_snapshot")
    if not snapshot:
        return None
    if "baseline_cost_usd" in snapshot:
        change = recorded_cost(c, uid) - snapshot["baseline_cost_usd"]
    else:
        # Older snapshots predate the lifetime baseline column.
        change = recorded_cost(c, uid, snapshot["checked_at"])
    return {
        **snapshot,
        "change_usd": change,
        "remaining_usd": max(0, snapshot["amount_usd"] - change),
    }


def _usage(c, uid, settings, now):
    start, end = cycle_bounds(now, settings)
    args = (uid, start.timestamp(), end.timestamp())
    closed = c.execute(
        "SELECT COALESCE(SUM(cost_usd),0) FROM usage_archive WHERE user_id=? AND created_at>=? AND created_at<?",
        args,
    ).fetchone()[0]
    text_cost = c.execute(
        "SELECT COALESCE(SUM(cost_usd),0) FROM usage_ledger WHERE user_id=? AND created_at>=? AND created_at<?",
        args,
    ).fetchone()[0]
    pending = c.execute(
        "SELECT COALESCE(SUM(reserved_usd),0),COUNT(*) FROM usage_ledger "
        "WHERE user_id=? AND status IN ('pending','uncertain')",
        (uid,),
    ).fetchone()
    used = float(closed + text_cost)
    reserved, unsettled = float(pending[0]), int(pending[1])
    for row in c.execute(
        f"SELECT * FROM live_sessions WHERE user_id=? AND ((created_at>=? AND created_at<?) OR status IN {ACTIVE})",
        args,
    ):
        in_period = start.timestamp() <= row["created_at"] < end.timestamp()
        cost = _voice_cost(row)
        if in_period:
            used += cost
        if row["status"] == "expired_unconfirmed":
            unsettled += 1
        elif row["status"] not in ("rejected", "closed", "reconciled"):
            # Assume all time since creation was active for admitting new work.
            # This covers delayed accounting and loss of the control connection.
            bound = max(
                cost, max(15, now - row["created_at"]) * row["active_rate"] / 60
            )
            reserved += max(0.0, bound - (cost if in_period else 0.0))
            unsettled += 1
        elif row["status"] == "closed" and not row["final_usage"]:
            unsettled += 1
    return dict(
        period_start=start.isoformat(),
        period_end=end.isoformat(),
        budget_usd=float(settings.get("budget_usd", 60)),
        estimated_usd=used,
        reserved_usd=reserved,
        unsettled=unsettled,
        rate_source=PRICE_SOURCE,
        price_updated=PRICE_DATE,
        buffer_usd=amount("BUDGET_BUFFER_USD", 0.10),
    )


def usage_summary(uid):
    settings = get_settings(uid)
    with db() as c:
        return _usage(c, uid, settings, time.time()) | {
            "account_credit": estimated_credit(c, uid, settings)
        }


def _admit(summary, extra):
    if (
        summary["estimated_usd"]
        + summary["reserved_usd"]
        + extra
        + summary["buffer_usd"]
        >= summary["budget_usd"]
    ):
        raise HTTPException(
            402, "本应用账期预算已达到安全阈值，请调整预算或等待下一账期。"
        )


def _write_lock(c):
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")


def reserve_text(uid, kind, model, *, max_input_tokens, max_output_tokens):
    now = time.time()
    settings = get_settings(uid)
    input_rate = amount("TEXT_INPUT_USD_PER_MTOK", 0.10)
    output_rate = amount("TEXT_OUTPUT_USD_PER_MTOK", 0.50)
    write_rate = amount("TEXT_CACHE_WRITE_USD_PER_MTOK", 0.125)
    # Upper bound includes the more expensive cache-write input tier.
    charged_input = max(input_rate, write_rate)
    reservation = (
        max_input_tokens * charged_input + max_output_tokens * output_rate
    ) / 1e6
    if min(max_input_tokens, max_output_tokens) < 0 or not math.isfinite(reservation):
        raise ValueError("Invalid token budget")
    ident = uuid.uuid4().hex
    with db() as c:
        _write_lock(c)
        _admit(_usage(c, uid, settings, now), reservation)
        c.execute(
            """INSERT INTO usage_ledger
             (id,user_id,kind,model,created_at,status,reserved_usd,input_rate,output_rate,price_date)
             VALUES(?,?,?,?,?,'pending',?,?,?,?)""",
            (
                ident,
                uid,
                kind,
                model,
                now,
                reservation,
                charged_input,
                output_rate,
                PRICE_DATE,
            ),
        )
    return ident


def reserve_flat(uid, kind, model, max_usd):
    """Reserve a dollar ceiling for a tool call or a mixed-modality response."""
    if not math.isfinite(max_usd) or max_usd < 0:
        raise ValueError("Invalid cost ceiling")
    ident, now = uuid.uuid4().hex, time.time()
    settings = get_settings(uid)
    with db() as c:
        _write_lock(c)
        _admit(_usage(c, uid, settings, now), max_usd)
        c.execute(
            """INSERT INTO usage_ledger
               (id,user_id,kind,model,created_at,status,reserved_usd,input_rate,output_rate,price_date)
               VALUES(?,?,?,?,?,'pending',?,0,0,?)""",
            (ident, uid, kind, model, now, max_usd, PRICE_DATE),
        )
    return ident


def settle_flat(uid, ident, cost_usd, request_id=None, *, input_tokens=None, output_tokens=None):
    if not math.isfinite(cost_usd) or cost_usd < 0:
        raise ValueError("Invalid metered cost")
    with db() as c:
        _write_lock(c)
        duplicate = request_id and c.execute(
            "SELECT 1 FROM usage_ledger WHERE response_id=? AND id<>?",
            (request_id, ident),
        ).fetchone()
        c.execute(
            """UPDATE usage_ledger SET status=?, cost_usd=?, reserved_usd=0,
                      response_id=?, input_tokens=?, output_tokens=?
               WHERE user_id=? AND id=? AND status IN ('pending','uncertain')""",
            ("duplicate" if duplicate else "estimated", 0 if duplicate else cost_usd,
             None if duplicate else request_id, input_tokens, output_tokens, uid, ident),
        )


def reserve_image(uid, model):
    # One low-quality square, text-only input, and no partial images.
    now = time.time()
    settings = get_settings(uid)
    reserve = amount("IMAGE_RESERVE_USD", 0.25)
    input_rate = amount("IMAGE_TEXT_USD_PER_MTOK", 5)
    output_rate = amount("IMAGE_OUTPUT_USD_PER_MTOK", 30)
    ident = uuid.uuid4().hex
    with db() as c:
        _write_lock(c)
        _admit(_usage(c, uid, settings, now), reserve)
        c.execute(
            """INSERT INTO usage_ledger
            (id,user_id,kind,model,created_at,status,reserved_usd,input_rate,output_rate,price_date)
            VALUES(?,?,'banner',?,?,'pending',?,?,?,?)""",
            (ident, uid, model, now, reserve, input_rate, output_rate, PRICE_DATE),
        )
    return ident


def settle_text(uid, reservation_id, response_id, input_tokens, output_tokens):
    if (
        not response_id
        or not isinstance(input_tokens, int)
        or not isinstance(output_tokens, int)
        or min(input_tokens, output_tokens) < 0
    ):
        fail_text(uid, reservation_id, uncertain=True)
        return
    with db() as c:
        _write_lock(c)
        r = c.execute(
            "SELECT * FROM usage_ledger WHERE user_id=? AND id=?", (uid, reservation_id)
        ).fetchone()
        if r is None or r["status"] not in ("pending", "uncertain"):
            return
        duplicate = c.execute(
            "SELECT 1 FROM usage_ledger WHERE response_id=?", (response_id,)
        ).fetchone()
        if duplicate:
            c.execute(
                "UPDATE usage_ledger SET status='duplicate',reserved_usd=0 WHERE id=?",
                (reservation_id,),
            )
            return
        cost = (input_tokens * r["input_rate"] + output_tokens * r["output_rate"]) / 1e6
        c.execute(
            """UPDATE usage_ledger SET status='estimated',reserved_usd=0,cost_usd=?,
                  response_id=?,input_tokens=?,output_tokens=? WHERE id=?""",
            (cost, response_id, input_tokens, output_tokens, reservation_id),
        )


def fail_text(uid, reservation_id, *, uncertain):
    with db() as c:
        c.execute(
            """UPDATE usage_ledger SET status=?,reserved_usd=CASE WHEN ? THEN reserved_usd ELSE 0 END
                     WHERE id=? AND user_id=? AND status IN ('uncertain','pending')""",
            ("uncertain" if uncertain else "rejected", uncertain, reservation_id, uid),
        )


def assert_deletable(c, uid, attempt_id=None):
    clause = " AND attempt_id=?" if attempt_id is not None else ""
    args = (uid, attempt_id) if attempt_id is not None else (uid,)
    if c.execute(
        f"SELECT 1 FROM live_sessions WHERE user_id=? AND status IN {ACTIVE}{clause}",
        args,
    ).fetchone():
        raise HTTPException(409, "请先关闭练习并等待服务端确认回收会话。")
    if (
        attempt_id is None
        and c.execute(
            "SELECT 1 FROM usage_ledger WHERE user_id=? AND status='pending'", (uid,)
        ).fetchone()
    ):
        raise HTTPException(409, "文字任务仍在处理，请在结束后重试。")


def delete_live_records(c, uid, attempt_id=None):
    assert_deletable(c, uid, attempt_id)
    if attempt_id is not None:
        rows = c.execute(
            "SELECT * FROM live_sessions WHERE user_id=? AND attempt_id=?",
            (uid, attempt_id),
        ).fetchall()
        c.executemany(
            "INSERT INTO usage_archive(user_id,created_at,cost_usd) VALUES(?,?,?)",
            [(uid, r["created_at"], _voice_cost(r)) for r in rows],
        )
        c.execute(
            "DELETE FROM live_sessions WHERE user_id=? AND attempt_id=?",
            (uid, attempt_id),
        )
    else:
        for table in ("live_sessions", "usage_ledger", "usage_archive"):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))


def _row(lid, uid=None):
    with db() as c:
        r = c.execute("SELECT * FROM live_sessions WHERE id=?", (lid,)).fetchone()
    if r is None or (uid is not None and uid != r["user_id"]):
        raise HTTPException(404, "找不到该语音会话。")
    return dict(r)


def _lease(uid, aid=None):
    with db() as c:
        row = c.execute(
            f"SELECT * FROM live_sessions WHERE user_id=? AND status IN {ACTIVE}",
            (uid,),
        ).fetchone()
    return dict(row) if row and (aid is None or aid == row["attempt_id"]) else None


def _reserve_live(uid, aid):
    now = time.time()
    settings = get_settings(uid)
    rate = amount("LIVE_ACTIVE_USD_PER_MIN", 0.05)
    with db() as c:
        _write_lock(c)
        if c.execute(
            f"SELECT 1 FROM live_sessions WHERE user_id=? AND status IN {ACTIVE}",
            (uid,),
        ).fetchone():
            raise HTTPException(409, "已有语音会话或关闭等待确认，请返回原练习。")
        _admit(_usage(c, uid, settings, now), 15 * rate / 60)
        lid = uuid.uuid4().hex
        c.execute(
            """INSERT INTO live_sessions (id,user_id,attempt_id,created_at,heartbeat_at,
            cycle_end,max_seconds,status,active_rate,standby_rate,price_date,model)
            VALUES(?,?,?,?,?,?,?,'creating',?,?,?,?)""",
            (
                lid,
                uid,
                aid,
                now,
                now,
                cycle_bounds(now, settings)[1].timestamp(),
                int(amount("MAX_LIVE_SECONDS", 1800, 1)),
                rate,
                amount("LIVE_STANDBY_USD_PER_MIN", 0.02),
                PRICE_DATE,
                os.getenv("LIVE_MODEL", "gpt-live-1.1"),
            ),
        )
        return lid


def _snapshot(c, lid, event):
    snap = provider.usage_snapshot(event)
    if not snap:
        return
    # A sideband reattach may replay older snapshots. A final event with the
    # same total can add a breakdown that was absent in the preceding update.
    c.execute(
        """UPDATE live_sessions SET seconds=?,
        active_seconds=CASE WHEN ?>COALESCE(seconds,-1) THEN ? ELSE COALESCE(?,active_seconds) END,
        paused_seconds=CASE WHEN ?>COALESCE(seconds,-1) THEN ? ELSE COALESCE(?,paused_seconds) END,
        snapshot_at=? WHERE id=? AND (seconds IS NULL OR seconds<=?)""",
        (
            snap["seconds"],
            snap["seconds"],
            snap["active_seconds"],
            snap["active_seconds"],
            snap["seconds"],
            snap["paused_seconds"],
            snap["paused_seconds"],
            time.time(),
            lid,
            snap["seconds"],
        ),
    )


@dataclass
class Link:
    stream: object
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    reader: asyncio.Task | None = None
    closing: bool = False


_links: dict[str, Link] = {}
_jobs: set[asyncio.Task] = set()
_creations: set[asyncio.Task] = set()
_recovering: set[str] = set()
_retry_at: dict[str, float] = {}
_monitor = None


def _background(coro):
    task = asyncio.create_task(coro)
    _jobs.add(task)

    def finished(t):
        _jobs.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning(
                "Background voice operation failed (%s)", type(t.exception()).__name__
            )

    task.add_done_callback(finished)
    return task


def _forget_tasks(c, lid):
    c.execute(
        "UPDATE delegation_tasks SET status='stale' WHERE live_id=? AND status='pending'",
        (lid,),
    )


def _lesson_lost(row, reason):
    from . import practice

    try:
        practice.live_lost(row["user_id"], row["attempt_id"], row["id"], reason)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise


def _stop_clock(row, reason, *, at=None):
    from . import practice

    # Even if saving lesson state fails, reclaim the upstream call and preserve
    # the usage row. A subsequent terminal event also tries to freeze the clock.
    try:
        practice.stop_clock(row["user_id"], row["attempt_id"], row["id"], reason, at=at)
    except Exception as exc:
        log.warning("Could not freeze lesson clock (%s)", type(exc).__name__)


def _mark_uncertain(lid, reason):
    with db() as c:
        result = c.execute(
            f"""UPDATE live_sessions SET status='unconfirmed',reason=COALESCE(reason,?)
                           WHERE id=? AND status IN {ACTIVE}""",
            (reason, lid),
        )
        _forget_tasks(c, lid)
    if result.rowcount:
        _lesson_lost(_row(lid), reason)


async def _send(link, event):
    await asyncio.wait_for(link.stream.send(event), timeout=5)


async def _attach(row):
    stream = await asyncio.wait_for(provider.attach(row["provider_id"]), timeout=10)
    link = Link(stream=stream)
    _links[row["id"]] = link
    link.reader = _background(_read(row, link))
    return link


async def _read(row, link):
    lid, uid, aid = row["id"], row["user_id"], row["attempt_id"]
    try:
        async for event in link.stream:
            kind = event.get("type")
            if kind not in (
                "session.started",
                "session.closed",
                "session.usage.updated",
                "session.delegation.created",
                "session.input_transcript.delta",
                "session.output_transcript.delta",
                "error",
            ):
                continue
            eid = event.get("event_id")
            if not isinstance(eid, str) or not eid:
                continue
            with db() as c:
                first = c.execute(
                    "INSERT OR IGNORE INTO live_session_events VALUES(?,?,?,?)",
                    (uid, lid, eid, kind),
                ).rowcount
                if kind == "session.started":
                    config = event.get("session") or {}
                    expiry = config.get("expires_at")
                    if (
                        config.get("id") == row["provider_id"]
                        and type(expiry) is int
                        and expiry >= row["created_at"]
                    ):
                        c.execute(
                            "UPDATE live_sessions SET provider_expires_at=? WHERE id=?",
                            (expiry, lid),
                        )
                if kind in ("session.closed", "session.usage.updated"):
                    _snapshot(c, lid, event)
                if kind == "session.closed":
                    c.execute(
                        """UPDATE live_sessions SET status='closed',closed_at=?,final_usage=?,final_reason=?,
                                 reason=COALESCE(reason,?) WHERE id=?""",
                        (
                            time.time(),
                            bool(provider.usage_snapshot(event)),
                            event.get("reason"),
                            event.get("reason"),
                            lid,
                        ),
                    )
                    _forget_tasks(c, lid)
            if kind == "session.closed":
                link.closed.set()
                final = _row(lid)
                _lesson_lost(final, final["reason"] or "remote_close")
                break
            if not first and not kind.endswith("_transcript.delta"):
                continue
            current = _row(lid)
            if kind.endswith("_transcript.delta") and current["reason"] != "discard":
                # Practice ingestion separately deduplicates event_id. Keep
                # closing-phase user speech while the current lesson allows it.
                from . import practice

                practice.ingest(uid, aid, lid, event)
            elif kind == "session.delegation.created" and current["status"] == "active":
                delegation = provider.delegation_id(event)
                if delegation:
                    await _queue_delegation(
                        current, link, delegation, event.get("offset_ms")
                    )
            elif kind == "error" and current["status"] == "active":
                # Stop an uncontrolled call on runtime/command errors. Never
                # expose provider payloads (which may include user speech).
                _background(_close(lid, "provider_error"))
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except Exception as e:
        log.warning("Voice sideband interrupted (%s)", type(e).__name__)
    finally:
        if _links.get(lid) is link:
            _links.pop(lid, None)
            if not link.closed.is_set():
                _mark_uncertain(lid, "sideband_lost")
        try:
            await asyncio.wait_for(link.stream.close(), timeout=3)
        except Exception:
            pass


async def _queue_delegation(row, link, ident, offset_ms):
    from . import practice

    lid, uid, aid = row["id"], row["user_id"], row["attempt_id"]
    lesson = practice.state(uid, aid)
    with db() as c:
        count = c.execute(
            """SELECT COUNT(*) FROM delegation_tasks d JOIN live_sessions s ON s.id=d.live_id
                             WHERE s.user_id=? AND s.attempt_id=?""",
            (uid, aid),
        ).fetchone()[0]
        status = (
            "limit" if count >= int(amount("MAX_DELEGATIONS", 12, 1)) else "pending"
        )
        inserted = c.execute(
            "INSERT OR IGNORE INTO delegation_tasks VALUES(?,?,?,?,?)",
            (uid, lid, ident, lesson["version"], status),
        ).rowcount
    if not inserted:
        return
    if status == "limit":
        _background(
            _send(
                link,
                provider.commentary_command(
                    "Please use the practice controls for this request.", ident
                ),
            )
        )
    else:
        # Pin the learner evidence to the provider timeline before scheduling
        # the paid intent request. Later speech must not authorize this action.
        transcript = (
            practice.recent_input(uid, aid, lid, offset_ms=offset_ms)
            if type(offset_ms) is int
            else ""
        )
        _background(_delegate(row, link, ident, lesson, transcript))


async def _delegate(row, link, ident, lesson, transcript):
    from . import learning, practice

    uid, aid, lid = row["user_id"], row["attempt_id"], row["id"]
    status = "stale"
    try:
        if (
            _row(lid)["status"] != "active"
            or lesson["version"] != practice.state(uid, aid)["version"]
        ):
            return
        await _send(link, provider.thinking_command("", ident))
        action = (
            await asyncio.wait_for(
                learning.recognize_intent(uid, transcript, str(lesson["stage"])),
                timeout=35,
            )
            if transcript.strip()
            else "clarify"
        )
        if _row(lid)["status"] != "active" or _links.get(lid) is not link:
            return
        if practice.state(uid, aid)["version"] != lesson["version"]:
            return
        if action == "explain_zh":
            action = "chinese"
        if action not in {
            "request_hint",
            "retry_question",
            "repeat_question",
            "change_pace",
            "advance_stage",
            "pause_practice",
            "finish_practice",
            "chinese",
        }:
            await _send(
                link,
                provider.commentary_command(
                    "Please clarify which practice control you want.", ident
                ),
            )
            status = "clarification"
            return
        result = practice.apply_action(
            uid, aid, action, f"voice-{lid}-{ident}", lesson["version"], live_id=lid
        )
        if result.get("changed"):
            status = "applied"
            with db() as c:
                c.execute(
                    "UPDATE delegation_tasks SET status='applied' WHERE live_id=? AND delegation_id=?",
                    (lid, ident),
                )
            # The operation is committed before sending its result. A rotation
            # retires this audio epoch; do not play a success message on it.
            if result["transport"] == "keep":
                await _send(
                    link,
                    provider.commentary_command(
                        f"The application applied {action.replace('_', ' ')}. Follow the current stage.",
                        ident,
                    ),
                )
            await after_action(uid, aid, result)
    except Exception:
        if status != "applied":
            status = "failed"
        if _links.get(lid) is link and _row(lid)["status"] == "active":
            try:
                await _send(
                    link,
                    provider.commentary_command(
                        "Please use the on-screen controls to continue.", ident
                    ),
                )
            except Exception:
                pass
    finally:
        with db() as c:
            c.execute(
                "UPDATE delegation_tasks SET status=? WHERE live_id=? AND delegation_id=? AND status='pending'",
                (status, lid, ident),
            )


async def _close(lid, reason):
    """Install/listen for terminal event before sending close. Timeout is inconclusive."""
    row = _row(lid)
    if row["status"] not in ("closed", "rejected", "reconciled", "expired_unconfirmed"):
        with db() as c:
            c.execute(
                f"""UPDATE live_sessions SET status='closing',reason=COALESCE(reason,?)
                         WHERE id=? AND status IN {ACTIVE}""",
                (reason, lid),
            )
            _forget_tasks(c, lid)
        if row["status"] == "active":
            _stop_clock(
                row,
                reason,
                at=row["heartbeat_at"] if reason == "heartbeat_timeout" else None,
            )
        link = _links.get(lid)
        if link:
            try:
                if not link.closing:
                    link.closing = True
                    try:
                        await _send(link, provider.close_command())
                    except Exception:
                        # A terminal frame may already be in the receive queue.
                        pass
                await asyncio.wait_for(
                    link.closed.wait(), timeout=amount("CLOSE_TIMEOUT_SECONDS", 6, 0.05)
                )
            except Exception:
                if not link.closed.is_set():
                    _mark_uncertain(lid, reason)
                    # Release this control socket and retry from a fresh attach.
                    # The upstream lease remains held until a terminal event.
                    if link.reader and link.reader is not asyncio.current_task():
                        link.reader.cancel()
            finally:
                if link.closed.is_set():
                    _retry_at.pop(lid, None)
                else:
                    _retry_at[lid] = time.monotonic() + 1
        elif row["status"] != "creating":
            _mark_uncertain(lid, reason)
    r = _row(lid)
    return {"status": r["status"], "reason": r["reason"]}


async def close_attempt(uid, aid, reason):
    r = _lease(uid, aid)
    return (
        await _close(r["id"], reason)
        if r
        else {"status": "closed", "reason": "no_lease"}
    )


async def close_for_logout(uid):
    row = _lease(uid)
    if row:
        return await asyncio.shield(_background(_close(row["id"], "logout")))
    return {"status": "closed", "reason": "no_lease"}


async def instruct(uid, aid, text):
    row = _lease(uid, aid)
    if row and row["status"] == "active" and row["id"] in _links:
        try:
            await _send(_links[row["id"]], provider.instructions_command(text))
        except Exception:
            await _close(row["id"], "control_failed")
            raise HTTPException(503, "语音指令未能交付，已请求暂停。请稍后继续。")


async def after_action(uid, aid, result):
    if not result.get("changed"):
        return
    row = _lease(uid, aid)
    if not row:
        return
    # Compare the persisted binding if present so a late button callback can
    # never steer a newer transport after an epoch switch.
    expected = result.get("live_id")
    if expected and expected != row["id"]:
        return
    from . import practice

    current = practice.state(uid, aid)
    if (
        current["version"] != result["version"]
        and current["transport"] != result["transport"]
    ):
        return
    if current["version"] != result["version"] and result["transport"] == "keep":
        return
    if result.get("transport") in ("close", "rotate"):
        if result.get("instruction") and result.get("transport") == "rotate":
            # The next session also receives the new stage. Retirement cannot
            # depend on the instruction being acknowledged or playable.
            try:
                await instruct(uid, aid, result["instruction"])
            finally:
                await _close(row["id"], "rotate")
        else:
            await _close(
                row["id"],
                "rotate"
                if result.get("transport") == "rotate"
                else ("finished" if result.get("status") == "finished" else "pause"),
            )
    elif result.get("instruction"):
        await instruct(uid, aid, result["instruction"])


async def _recover(row):
    lid = row["id"]
    try:
        if not row["provider_id"] or _row(lid)["status"] not in (
            "closing",
            "unconfirmed",
        ):
            return
        # Do not redeliver SDP. Restart / sideband failure closes the old call.
        if lid not in _links:
            await _attach(row)
        await _close(lid, row["reason"] or "server_recovery")
    except Exception:
        _mark_uncertain(lid, row["reason"] or "recovery_pending")
    finally:
        if _row(lid)["status"] == "unconfirmed":
            _retry_at[lid] = time.monotonic() + 10
        else:
            _retry_at.pop(lid, None)
        _recovering.discard(lid)


async def _check(row, now):
    from . import practice

    lid, uid, aid = row["id"], row["user_id"], row["attempt_id"]
    if row["status"] in ("unconfirmed", "closing"):
        expiry = row.get("provider_expires_at")
        if (
            expiry
            and now > expiry + 30
            and lid not in _links
            and lid not in _recovering
        ):
            # Provider-declared expiry ends exclusivity. Final billing remains
            # unresolved. Never use our own duration setting as provider proof.
            with db() as c:
                c.execute(
                    "UPDATE live_sessions SET status='expired_unconfirmed',closed_at=? "
                    "WHERE id=? AND status IN ('unconfirmed','closing')",
                    (expiry, lid),
                )
            _retry_at.pop(lid, None)
            return
        if (
            row["provider_id"]
            and lid not in _links
            and lid not in _recovering
            and time.monotonic() >= _retry_at.get(lid, 0)
        ):
            _recovering.add(lid)
            _background(_recover(row))
        return
    if row["status"] == "creating":
        # create() has its own timeout; do not race its initial attach.
        return
    reason = None
    if now - row["heartbeat_at"] >= amount("HEARTBEAT_TIMEOUT_SECONDS", 20, 2):
        reason = "heartbeat_timeout"
    elif row["ready_at"] is None and now - row["created_at"] > 45:
        reason = "connection_timeout"
    elif now - row["created_at"] >= row["max_seconds"]:
        reason = "duration_limit"
    elif now >= row["cycle_end"]:
        reason = "billing_period_ended"
    else:
        try:
            settings = get_settings(uid)
            with db() as c:
                _admit(_usage(c, uid, settings, now), 0)
        except HTTPException:
            reason = "budget_limit"
    if reason is not None:
        _background(_close(lid, reason))
        return
    result = practice.tick(uid, aid)
    if result.get("changed"):
        _background(after_action(uid, aid, result))


async def _watch():
    while True:
        await asyncio.sleep(0.5)
        with db() as c:
            rows = [
                dict(r)
                for r in c.execute(
                    f"SELECT * FROM live_sessions WHERE status IN {ACTIVE}"
                )
            ]
        for row in rows:
            try:
                await _check(row, time.time())
            except Exception as e:
                log.warning("Voice watchdog error (%s)", type(e).__name__)
                if row["status"] == "active":
                    _background(_close(row["id"], "supervision_error"))


async def startup():
    global _monitor
    with db() as c:
        c.execute(f"""UPDATE live_sessions SET status='unconfirmed',reason=COALESCE(reason,'server_restart')
                      WHERE status IN {ACTIVE}""")
        c.execute("UPDATE delegation_tasks SET status='stale' WHERE status='pending'")
        c.execute("UPDATE usage_ledger SET status='uncertain' WHERE status='pending'")
        rows = [
            dict(r)
            for r in c.execute("SELECT * FROM live_sessions WHERE status='unconfirmed'")
        ]
    for row in rows:
        _stop_clock(row, row["reason"], at=row["heartbeat_at"])
        _lesson_lost(row, row["reason"])
    _monitor = asyncio.create_task(_watch())


async def shutdown():
    global _monitor
    if _monitor is not None:
        _monitor.cancel()
        await asyncio.gather(_monitor, return_exceptions=True)
        _monitor = None
    if _creations:
        # Let a shielded in-flight POST return its provider ID before draining.
        await asyncio.wait(tuple(_creations), timeout=32)
    await asyncio.gather(
        *(_close(lid, "server_shutdown") for lid in tuple(_links)),
        return_exceptions=True,
    )
    for t in tuple(_jobs):
        t.cancel()
    await asyncio.gather(*tuple(_jobs), return_exceptions=True)


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: str = Field(min_length=1, max_length=128)
    offer: str = Field(min_length=4, max_length=180000)


class HeartbeatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ready: bool = False
    version: int | None = None


class CloseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="pause", max_length=64)


async def _create(uid, aid, offer):
    from . import practice

    lesson = practice.state(uid, aid)
    if lesson["status"] == "finished":
        raise HTTPException(409, "练习已结束，请开始新的练习。")
    if not openai_key():
        raise HTTPException(
            503, "请在「我的」添加 API Key，或在服务器设置 OPENAI_API_KEY。"
        )
    instructions = practice.live_instructions(uid, aid)
    history = practice.live_history(uid, aid)
    opening = practice.live_opening(uid, aid)
    settings = get_settings(uid)
    lid = _reserve_live(uid, aid)
    known_id = False
    try:
        pid, answer = await provider.create(
            offer, instructions, settings.get("voice"), history=history, opening=opening
        )
        known_id = True
        with db() as c:
            c.execute("UPDATE live_sessions SET provider_id=? WHERE id=?", (pid, lid))
        await _attach(_row(lid))
        with db() as c:
            activated = c.execute(
                """UPDATE live_sessions SET status='active',heartbeat_at=?
                                     WHERE id=? AND status='creating'""",
                (time.time(), lid),
            ).rowcount
        if not activated:
            await _close(lid, "startup_cancelled")
            raise HTTPException(409, "连接已取消。")
        state = practice.bind_live(uid, aid, lid)
        # The supervised, bound lease already authorizes the initial media gate.
        # The ready heartbeat still starts the lesson clock after session.started.
        return {
            "session_id": lid,
            "answer": answer,
            "state": {k: v for k, v in state.items() if k != "scenario"},
        }
    except Exception as exc:
        recovered_id = getattr(exc, "provider_id", None)
        if isinstance(recovered_id, str) and recovered_id:
            known_id = True
            with db() as c:
                c.execute(
                    "UPDATE live_sessions SET provider_id=? WHERE id=?",
                    (recovered_id, lid),
                )
        if known_id or getattr(exc, "uncertain", True):
            _mark_uncertain(
                lid, "creation_unconfirmed" if not known_id else "attach_failed"
            )
            if known_id and lid in _links:
                await _close(lid, "setup_failed")
        else:
            with db() as c:
                c.execute(
                    "UPDATE live_sessions SET status='rejected',reason='provider_rejected' WHERE id=?",
                    (lid,),
                )
        if isinstance(exc, HTTPException):
            raise
        if isinstance(exc, provider.ProviderError):
            status = exc.status
            if status == 401:
                # Only require_user may send an HTTP 401 to the browser. A
                # failed sideband after creation still holds an unresolved lease.
                status = 502 if known_id or exc.uncertain else 424
            raise HTTPException(status, str(exc)) from None
        raise HTTPException(503, "语音服务未能建立受监管的连接，请稍后重试。") from None


@router.post("/api/live")
async def create_route(body: CreateBody, uid: str = Depends(require_user)):
    if not body.offer.startswith("v=0"):
        raise HTTPException(422, "SDP offer 格式无效。")
    # Keep accounting and attach/close running if the mobile request disappears.
    task = _background(_create(uid, body.attempt_id, body.offer))
    _creations.add(task)
    task.add_done_callback(_creations.discard)
    return await asyncio.shield(task)


@router.post("/api/live/{lid}/heartbeat")
async def heartbeat_route(
    lid: str, body: HeartbeatBody, uid: str = Depends(require_user)
):
    from . import practice

    r = _row(lid, uid)
    if r["status"] == "active":
        with db() as c:
            c.execute(
                "UPDATE live_sessions SET heartbeat_at=?,ready_at=CASE WHEN ? THEN COALESCE(ready_at,?) ELSE ready_at END WHERE id=? AND status='active'",
                (time.time(), body.ready, time.time(), lid),
            )
        if body.ready:
            practice.live_ready(uid, r["attempt_id"], lid, version=body.version)
    return {
        "status": r["status"],
        "reason": r["reason"],
        "state": practice.state(uid, r["attempt_id"]),
    }


@router.post("/api/live/{lid}/close")
async def close_route(lid: str, body: CloseBody, uid: str = Depends(require_user)):
    _row(lid, uid)
    reason = (
        body.reason
        if body.reason
        in {
            "pause",
            "finished",
            "hidden",
            "pagehide",
            "network",
            "media_lost",
            "playback_failed",
            "rotate",
            "disconnected",
            "permission",
            "logout",
            "client_error",
            "connection_timeout",
            "background",
            "navigation",
            "disconnect",
            "error",
            "finish",
            "retry",
            "abandoned",
        }
        else "client_close"
    )
    return await asyncio.shield(_background(_close(lid, reason)))


@router.get("/api/live/status")
def status_route(uid: str = Depends(require_user)):
    r = _lease(uid)
    return {
        "session": {
            "session_id": r["id"],
            "attempt_id": r["attempt_id"],
            "status": r["status"],
            "reason": r["reason"],
        }
        if r
        else None
    }


@router.get("/api/usage")
def usage_route(uid: str = Depends(require_user)):
    return usage_summary(uid)
