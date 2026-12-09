"""Offline tests of explicit topic generation, Image API serialization, and credit estimates."""

import asyncio
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2
from fastapi import HTTPException
from openai import AsyncOpenAI
from server import core, custom_topics, database, learning, live, practice


class CustomTopics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(
            os.environ,
            {
                "DATABASE_PATH": str(Path(tmp.name) / "test.db"),
                "OPENAI_API_KEY": "fixture-only",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        database.initialize()
        self.body = custom_topics.TopicRequest(
            scene="  在车站 改签车票  ", mode="everyday"
        )
        self.draft = learning.PlanDraft(
            titleZh="在车站改签",
            objectiveZh="问清票价差额",
            questionEn=[
                "Where are you headed?",
                "Which train do you need?",
                "Would tomorrow work?",
                "Is that correct?",
            ],
            cueBulletsEn=[],
            keywords=["change my ticket", "fare difference"],
            openingEn="Could I change…",
            allowedFactIds=[],
        )
        self.uid = "owner"

    async def make(self):
        with patch.object(
            learning, "structured", AsyncMock(return_value=self.draft)
        ) as generate:
            first, again = await asyncio.gather(
                *[custom_topics.make_topic(self.body, self.uid) for _ in range(2)]
            )
            self.assertEqual(first["id"], again["id"])
            generate.assert_awaited_once()
            self.assertEqual(
                generate.call_args.args[3]["requestedScene"], "在车站 改签车票"
            )
            return first

    async def test_roleplay_is_cached_owner_scoped_and_has_real_stage_progress(self):
        scene = await self.make()
        self.assertIn(
            scene["id"],
            [s["id"] for s in learning.library(self.uid, "everyday", "guided", True)],
        )
        self.assertIsNone(scene["cueCard"])
        state = practice.create_attempt(self.uid, scene["id"], "mock", 10)
        self.assertEqual(state["current_question"], self.draft.questionEn[0])
        self.assertIn("in character", practice.live_instructions(self.uid, state["id"]))
        self.assertEqual(
            [s["stage"] for s in scene["stagePlan"]], list(learning.DAILY_QUESTIONS)
        )
        self.assertEqual(
            sum(s["targetSeconds"] for s in learning.stage_plan("everyday", "mock", 5)),
            360,
        )
        with self.assertRaises(HTTPException) as err:
            custom_topics.custom_scenario("other", scene["id"])
        self.assertEqual(err.exception.status_code, 404)

    async def test_image_schema_billing_cache_and_private_file(self):
        scenario = await self.make()
        artwork = (core.ROOT / "web/art/rail.webp").read_bytes()
        self.assertIsNone(live.usage_summary(self.uid)["account_credit"])
        core.save_credit_snapshot(core.CreditSnapshot(amount_usd=18), self.uid)
        calls = []

        def handler(req):
            self.assertEqual(req.url.path, "/v1/images/generations")
            body = json.loads(req.content)
            calls.append(body)
            self.assertEqual(
                (body["model"], body["complexity"], body["output_format"], body["n"]),
                ("gpt-image-2.6-flare", "low", "webp", 1),
            )
            self.assertIn(scenario["openerEn"], body["prompt"])
            return httpx2.Response(
                200,
                json={
                    "created": int(time.time()),
                    "data": [{"b64_json": base64.b64encode(artwork).decode()}],
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 2000,
                        "total_tokens": 3000,
                    },
                },
            )

        def client(**opts):
            return AsyncOpenAI(
                **opts,
                base_url="http://fixture.test/v1",
                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
            )

        with patch.object(custom_topics, "AsyncOpenAI", client):
            a, b = await asyncio.gather(
                *[
                    custom_topics.generate_banner(scenario["id"], self.uid)
                    for _ in range(2)
                ]
            )
        self.assertEqual(a["bannerUrl"], b["bannerUrl"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            custom_topics.read_banner(scenario["id"], self.uid).body, artwork
        )
        with self.assertRaises(HTTPException):
            custom_topics.read_banner(scenario["id"], "other")
        credit = live.usage_summary(self.uid)["account_credit"]
        self.assertAlmostEqual(credit["remaining_usd"], 18 - 0.065)
        core.save_credit_snapshot(core.CreditSnapshot(amount_usd=15), self.uid)
        self.assertEqual(
            live.usage_summary(self.uid)["account_credit"]["remaining_usd"], 15
        )
        with core.db() as c:
            learning.delete_learning_records(c, self.uid)
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM scenario_banners").fetchone()[0], 0
            )

    async def test_budget_refusal_preserves_topic_and_migration_keeps_old_credit(self):
        s = await self.make()
        with core.db() as c:
            core.update_settings(
                c,
                self.uid,
                {
                    "budget_usd": 0.1,
                    "credit_snapshot": {
                        "amount_usd": 10,
                        "checked_at": int(time.time()) - 22,
                    },
                },
            )
            c.execute(
                "INSERT INTO usage_archive(user_id,created_at,cost_usd) VALUES(?,?,?)",
                (self.uid, time.time() - 80, 2),
            )
            c.execute(
                "INSERT INTO usage_archive(user_id,created_at,cost_usd) VALUES(?,?,?)",
                (self.uid, time.time() - 8, 0.19),
            )
        with self.assertRaises(HTTPException) as err:
            await custom_topics.generate_banner(s["id"], self.uid)
        self.assertEqual(err.exception.status_code, 402)
        self.assertNotIn("bannerUrl", learning.get_scenario(self.uid, s["id"]))
        self.assertAlmostEqual(
            live.usage_summary(self.uid)["account_credit"]["remaining_usd"], 9.81
        )
        self.assertEqual(len(core.VOICES), 12)
        for v in core.VOICES:
            self.assertEqual(core.Preferences(voice=v).voice, v)
