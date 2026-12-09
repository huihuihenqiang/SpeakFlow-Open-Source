"""Exercise the supervisor with a private SQLite file and an in-process sideband double."""

import asyncio
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from server import core, live, practice


class ControlStream:
    def __init__(self, *, terminal=True):
        self.events = asyncio.Queue()
        self.commands = []
        self.terminal = terminal
        self.disconnected = False

    async def __aiter__(self):
        while True:
            event = await self.events.get()
            if event is None:
                return
            yield event

    async def send(self, event):
        self.commands.append(event)
        if event["type"] == "session.close" and self.terminal:
            await self.events.put(
                {
                    "type": "session.closed",
                    "reason": "close_requested",
                    "event_id": "terminal",
                    "usage": {
                        "seconds": 90,
                        "active_seconds": 60,
                        "paused_seconds": 30,
                    },
                }
            )

    async def close(self):
        self.disconnected = True


class SupervisionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(patch.stopall)
        patch.dict(
            os.environ,
            {
                "DATABASE_PATH": str(Path(temp.name) / "db.sqlite"),
                "BUDGET_BUFFER_USD": ".10",
                "CLOSE_TIMEOUT_SECONDS": ".09",
                "MAX_LIVE_SECONDS": "1800",
                "HEARTBEAT_TIMEOUT_SECONDS": "20",
                "LIVE_ACTIVE_USD_PER_MIN": ".05",
                "LIVE_STANDBY_USD_PER_MIN": ".02",
            },
        ).start()
        with core.db() as c:
            core.init_core(c)
            live.init_live(c)
        self.freeze = patch.object(practice, "stop_clock").start()
        self.lost = patch.object(practice, "live_lost").start()
        self.tick = patch.object(
            practice, "tick", return_value={"changed": False}
        ).start()
        live._retry_at.clear()
        live._recovering.clear()

    async def asyncTearDown(self):
        await live.shutdown()

    def lease(self, user="a", attempt="lesson"):
        lid = live._reserve_live(user, attempt)
        with core.db() as c:
            c.execute(
                "UPDATE live_sessions SET provider_id='upstream',status='active',ready_at=? WHERE id=?",
                (time.time(), lid),
            )
        return lid

    def attached(self, lid, stream):
        patch.object(
            live.provider, "attach", new=AsyncMock(return_value=stream)
        ).start()
        return live._attach(live._row(lid))

    def test_parallel_lease_transaction_and_ownership(self):
        def start(i):
            try:
                return live._reserve_live("a", str(i))
            except HTTPException as e:
                return e.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(start, range(4)))
        ids = [s for s in results if isinstance(s, str)]
        self.assertEqual(len(ids), 1)
        self.assertEqual(results.count(409), 3)
        with self.assertRaises(HTTPException) as e:
            live._row(ids[0], "other")
        self.assertEqual(e.exception.status_code, 404)

    def test_text_reservation_dedup_and_safe_buffer(self):
        args = dict(max_input_tokens=1_000_000, max_output_tokens=1_000_000)
        r1 = live.reserve_text("a", "plan", "luna", **args)
        live.fail_text("a", r1, uncertain=True)
        self.assertGreater(live.usage_summary("a")["reserved_usd"], 0.5)
        r2 = live.reserve_text("a", "plan", "luna", **args)
        live.settle_text("a", r1, "r1", 1000, 100)
        live.settle_text("a", r1, "r1", 1000, 100)
        live.settle_text("a", r2, "r1", 1000, 100)
        summary = live.usage_summary("a")
        self.assertAlmostEqual(summary["estimated_usd"], 0.000175)
        self.assertEqual(summary["unsettled"], 0)
        with core.db() as c:
            core.update_settings(c, "a", {"budget_usd": 0.105})
        with self.assertRaises(HTTPException) as e:
            live._reserve_live("a", "attempt")
        self.assertEqual(e.exception.status_code, 402)
        with self.assertRaises(HTTPException):
            live.reserve_text("a", "review", "luna", **args)

    async def test_discard_removes_only_owned_content_and_collects_final_usage(self):
        from server import database, main

        database.initialize()
        with core.db() as c:
            sid = c.execute("SELECT id FROM scenarios WHERE mode='ielts' AND style='guided' LIMIT 1").fetchone()[0]
        a = practice.create_attempt("a", sid)
        other = practice.create_attempt("b", sid)
        lid = self.lease("a", a["id"])
        practice.bind_live("a", a["id"], lid)
        practice.ingest("a", a["id"], lid, {
            "type": "session.input_transcript.delta", "event_id": "discard-me",
            "delta": "My private answer", "start_ms": 0, "end_ms": 400,
        })
        stream = ControlStream(terminal=False)
        await self.attached(lid, stream)
        await main.discard_attempt(a["id"], "b")
        self.assertEqual(practice.state("a", a["id"])["id"], a["id"])
        with core.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM transcript_segments").fetchone()[0], 1)
        with self.assertRaises(HTTPException) as forbidden:
            await main.erase_attempt(a["id"], "b")
        self.assertEqual(forbidden.exception.status_code, 404)
        result = await main.erase_attempt(a["id"], "a")
        self.assertTrue(result["deleted"])
        self.assertEqual(result["session_status"], "unconfirmed")
        self.assertEqual([c["type"] for c in stream.commands], ["session.close"])
        with core.db() as c:
            for table in ("question_attempts", "transcript_segments", "transcript_events", "practice_operations"):
                self.assertIsNone(c.execute(
                    f"SELECT 1 FROM {table} WHERE practice_attempt_id=?", (a["id"],)
                ).fetchone())
            self.assertIsNone(c.execute("SELECT 1 FROM practice_attempts WHERE id=?", (a["id"],)).fetchone())
            self.assertIsNone(c.execute("SELECT 1 FROM usage_ledger WHERE kind='review'").fetchone())
        self.assertEqual(practice.state("b", other["id"])["id"], other["id"])
        # Late speech and terminal usage from a reconnect cannot restore content.
        recovered = ControlStream()
        await self.attached(lid, recovered)
        await recovered.events.put({"type":"session.input_transcript.delta","event_id":"late","delta":"late words"})
        result = await main.discard_attempt(a["id"], "a")
        self.assertEqual(result["session_status"], "closed")
        self.assertAlmostEqual(live.usage_summary("a")["estimated_usd"], .06)
        self.assertTrue((await main.discard_attempt(a["id"], "a"))["deleted"])

    async def test_cumulative_usage_replay_final_and_delete(self):
        lid = self.lease()
        stream = ControlStream()
        await self.attached(lid, stream)
        for eid, seconds in [("e1", 12), ("e1", 12), ("e2", 26), ("e3", 15)]:
            await stream.events.put(
                {
                    "type": "session.usage.updated",
                    "event_id": eid,
                    "usage": {"seconds": seconds},
                }
            )
        await asyncio.sleep(0.02)
        self.assertEqual(live._row(lid)["seconds"], 26)
        result = await live._close(lid, "pause")
        self.assertEqual(result["status"], "closed")
        self.assertTrue(stream.disconnected)
        self.assertEqual([c["type"] for c in stream.commands], ["session.close"])
        self.assertAlmostEqual(live.usage_summary("a")["estimated_usd"], 0.06)
        with core.db() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM live_session_events").fetchone()[0], 4
            )
            live.delete_live_records(c, "a", "lesson")
        self.assertAlmostEqual(live.usage_summary("a")["estimated_usd"], 0.06)
        with core.db() as c:
            live.delete_live_records(c, "a")
        self.assertEqual(live.usage_summary("a")["estimated_usd"], 0)

    async def test_unconfirmed_does_not_unlock_lease_and_can_recover(self):
        lid = self.lease()
        stream = ControlStream(terminal=False)
        await self.attached(lid, stream)
        result = await live._close(lid, "hidden")
        await asyncio.sleep(0)
        self.assertEqual(result["status"], "unconfirmed")
        with self.assertRaises(HTTPException):
            live._reserve_live("a", "replacement")
        with core.db() as c, self.assertRaises(HTTPException):
            live.assert_deletable(c, "a")
        fixed = ControlStream()
        with patch.object(live.provider, "attach", new=AsyncMock(return_value=fixed)):
            await live._recover(live._row(lid))
        self.assertEqual(live._row(lid)["status"], "closed")
        self.assertTrue(live._reserve_live("a", "replacement"))

    async def test_watchdog_closes_existing_on_budget_heartbeat_or_duration(self):
        for reason in ["heartbeat_timeout", "duration_limit", "budget_limit"]:
            uid = reason
            lid = self.lease(uid)
            await self.attached(lid, ControlStream())
            with core.db() as c:
                if reason == "heartbeat_timeout":
                    c.execute(
                        "UPDATE live_sessions SET heartbeat_at=0 WHERE id=?", (lid,)
                    )
                if reason == "duration_limit":
                    c.execute(
                        "UPDATE live_sessions SET max_seconds=0 WHERE id=?", (lid,)
                    )
                if reason == "budget_limit":
                    core.update_settings(c, uid, {"budget_usd": 0})
            await live._check(live._row(lid), time.time())
            await asyncio.sleep(0.02)
            self.assertEqual(live._row(lid)["reason"], reason)
            self.assertEqual(live._row(lid)["status"], "closed")

    async def test_restart_does_not_drop_unclosed_provider_or_text_reservation(self):
        lid = self.lease()
        live.reserve_text(
            "a", "review", "luna", max_input_tokens=100, max_output_tokens=100
        )
        stream = ControlStream()
        with patch.object(live.provider, "attach", new=AsyncMock(return_value=stream)):
            await live.startup()
            self.assertEqual(live._row(lid)["status"], "unconfirmed")
            await asyncio.sleep(0.65)
        self.assertEqual(live._row(lid)["status"], "closed")
        self.assertEqual(stream.commands[0]["type"], "session.close")
        self.assertEqual(live.usage_summary("a")["unsettled"], 1)

    async def test_no_key_or_rejected_creation_does_not_charge(self):
        patch.object(practice, "state", return_value={"status": "ready"}).start()
        patch.dict(os.environ, {"OPENAI_API_KEY": ""}).start()
        with self.assertRaises(HTTPException) as e:
            await live._create("a", "lesson", "v=0")
        self.assertEqual(e.exception.status_code, 503)
        self.assertIsNone(live._lease("a"))
        patch.dict(os.environ, {"OPENAI_API_KEY": "test-placeholder"}).start()
        for name, value in [
            ("live_instructions", "instructions"),
            ("live_history", []),
            ("live_opening", None),
        ]:
            patch.object(practice, name, create=True, return_value=value).start()
        with patch.object(
            live.provider,
            "create",
            side_effect=live.provider.ProviderError(429, "limit"),
        ):
            with self.assertRaises(HTTPException) as e:
                await live._create("a", "lesson", "v=0")
        self.assertEqual(e.exception.status_code, 429)
        self.assertEqual(live.usage_summary("a")["estimated_usd"], 0)
        self.assertIsNone(live._lease("a"))

    def test_billing_cycle_clamps_nonexistent_day_in_user_timezone(self):
        zone = ZoneInfo("Asia/Shanghai")
        now = datetime(2028, 2, 29, 12, tzinfo=zone).timestamp()
        start, end = live.cycle_bounds(
            now, {"timezone": "Asia/Shanghai", "cycle_day": 31}
        )
        self.assertEqual(start.day, 29)
        self.assertEqual(end.day, 31)
        self.assertEqual(end.month, 3)


class LessonIntegrationTest(unittest.IsolatedAsyncioTestCase):
    """Real SQLite, lesson, HTTP handlers, sideband reader. Only external calls are doubled."""

    async def test_delegated_retry_is_idempotent_and_forced_floor_rotates(self):
        from server import database, learning

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(
                os.environ,
                {
                    "DATABASE_PATH": str(Path(temp) / "real.sqlite"),
                    "OPENAI_API_KEY": "test-local",
                },
            ),
        ):
            database.initialize()
            with core.db() as c:
                scenario = c.execute(
                    "SELECT id FROM scenarios WHERE style='guided' AND mode='ielts'"
                ).fetchone()[0]
            aid = practice.create_attempt("owner", scenario)["id"]
            stream = ControlStream()
            with (
                patch.object(
                    live.provider,
                    "create",
                    new=AsyncMock(return_value=("session-1", "v=0")),
                ) as create,
                patch.object(
                    live.provider, "attach", new=AsyncMock(return_value=stream)
                ),
                patch.object(
                    learning,
                    "recognize_intent",
                    new=AsyncMock(return_value="retry_question"),
                ) as intent,
            ):
                r = await live._create("owner", aid, "v=0")
                lid = r["session_id"]
                await live.heartbeat_route(lid, live.HeartbeatBody(ready=True), "owner")
                events = [
                    {
                        "type": "session.started",
                        "event_id": "start",
                        "session": {
                            "id": "session-1",
                            "expires_at": int(time.time()) + 900,
                        },
                    },
                    {
                        "type": "session.input_transcript.delta",
                        "event_id": "a",
                        "delta": "Let me retry.",
                        "start_ms": 900,
                        "end_ms": 1060,
                    },
                    {
                        "type": "session.delegation.created",
                        "event_id": "delegate",
                        "delegation": {"id": "d-1", "target": "client"},
                        "offset_ms": 1080,
                    },
                    {
                        "type": "session.delegation.created",
                        "event_id": "delegate",
                        "delegation": {"id": "d-1", "target": "client"},
                        "offset_ms": 1080,
                    },
                ]
                for e in events:
                    await stream.events.put(e)
                await asyncio.sleep(0.08)
                intent.assert_awaited_once_with("owner", "Let me retry.", "part1")
                self.assertIsNotNone(live._row(lid)["provider_expires_at"])
                snapshot = practice.state("owner", aid)
                self.assertEqual(snapshot["retry_count"], 1)
                self.assertEqual(snapshot["live_id"], lid)
                self.assertEqual(create.await_count, 1)
                self.assertIn(
                    "session.commentary.append", [c["type"] for c in stream.commands]
                )
                floor = practice.apply_action(
                    "owner", aid, "floor", "floor1", snapshot["version"]
                )
                await live.after_action("owner", aid, floor)
                self.assertEqual(live._row(lid)["status"], "active")
                await stream.events.put(
                    {
                        "type": "session.output_transcript.delta",
                        "event_id": "suppressed",
                        "delta": "unheard",
                        "start_ms": 1300,
                        "end_ms": 1345,
                    }
                )
                await asyncio.sleep(0.02)
                release = practice.apply_action(
                    "owner", aid, "release_floor", "floor2", floor["version"]
                )
                await live.after_action("owner", aid, release)
                self.assertEqual(live._row(lid)["status"], "closed")
                self.assertEqual(live._row(lid)["reason"], "rotate")
                self.assertTrue(stream.disconnected)
                self.assertFalse(
                    any(
                        "unheard" in h["text"]
                        for h in practice.live_history("owner", aid)
                    )
                )
                self.assertEqual(
                    practice.transcript(aid, "owner")[-1]["playback"], "not_played"
                )

    async def test_expiry_and_operator_reconciliation(self):
        from server import reconcile

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(os.environ, {"DATABASE_PATH": str(Path(temp) / "db")}),
        ):
            with core.db() as c:
                core.init_core(c)
                live.init_live(c)
            lid = live._reserve_live("a", "old")
            now = time.time()
            with core.db() as c:
                c.execute(
                    "UPDATE live_sessions SET provider_expires_at=?,status='unconfirmed',created_at=? WHERE id=?",
                    (now - 31, now - 200, lid),
                )
            await live._check(live._row(lid), now)
            self.assertEqual(live._row(lid)["status"], "expired_unconfirmed")
            self.assertIsNone(live._lease("a"))
            self.assertEqual(live.usage_summary("a")["unsettled"], 1)
            reconcile.reconcile("live", lid, 0.07)
            self.assertAlmostEqual(live.usage_summary("a")["estimated_usd"], 0.07)
            self.assertEqual(live.usage_summary("a")["unsettled"], 0)
