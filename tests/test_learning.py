"""Exercisable learning and privacy contracts. All model results here are explicit fixtures."""

import asyncio
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2
from openai import AsyncOpenAI
from fastapi import HTTPException
from server import core, learning, practice, live


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(
            os.environ,
            {
                "DATABASE_PATH": str(Path(temp.name) / "db.sqlite3"),
                "OPENAI_API_KEY": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        with core.db() as conn:
            core.init_core(conn)
            practice.init_practice(conn)
            learning.init_learning(conn)
            live.init_live(conn)
        self.uid = "owner"

    def finished(self, transcript="It help me to travel."):
        a = practice.create_attempt(self.uid, "seed-ielts-map-guided")
        aid = a["id"]
        live_id = f"local-fixture-{aid}"
        practice.bind_live(self.uid, aid, live_id)
        practice.ingest(
            self.uid,
            aid,
            live_id,
            {
                "type": "session.input_transcript.delta",
                "event_id": "input1",
                "delta": transcript,
            },
        )
        s = practice.state(self.uid, aid)
        practice.apply_action(
            self.uid, aid, "finish_practice", "test-finish", s["version"]
        )
        return aid

    async def test_seeds_mock_structure_and_durations(self):
        catalog = learning.library(self.uid)
        ielts = [p for p in catalog if p["mode"] == "ielts" and p["style"] == "mock"]
        self.assertGreaterEqual(len({p["topicId"] for p in ielts}), 30)
        for scenario in ielts:
            plan = {v["stage"]: v["targetSeconds"] for v in scenario["stagePlan"]}
            self.assertEqual((plan["prep"], plan["monologue"]), (60, 120))
            self.assertTrue(660 <= sum(plan.values()) <= 840)
            self.assertEqual(
                scenario["cueCard"]["promptEn"],
                scenario["questionSeeds"][1]["questionEn"],
            )
            self.assertEqual(scenario["questionSeeds"][-1]["stage"], "part3")
        for scenario in learning.library(self.uid, "phd", "mock"):
            self.assertTrue(
                600 <= sum(s["targetSeconds"] for s in scenario["stagePlan"]) <= 900
            )

    async def test_cache_concurrency_refresh_fallback_and_profile_permissions(self):
        called = AsyncMock(side_effect=HTTPException(503, "不可用"))
        with patch.object(learning, "structured", called):
            a, b = await asyncio.gather(
                *(
                    learning.daily_plan(self.uid, "phd", "guided", 10, False)
                    for _ in range(2)
                )
            )
            self.assertEqual(a, b)
            self.assertEqual(called.await_count, 1)
            self.assertEqual(a["scenario"]["sourceType"], "curated_practice")
            self.assertEqual(a["scenario"]["allowedProfileFactIds"], [])
            ids = [a["scenario"]["topicId"]]
            for _ in range(4):
                plan = await learning.daily_plan(self.uid, "phd", "guided", 10, True)
                ids.append(plan["scenario"]["topicId"])
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(plan["scenario"]["version"], 5)
            self.assertEqual(
                learning.get_scenario(self.uid, a["scenario"]["id"]), a["scenario"]
            )
            with self.assertRaises(HTTPException) as error:
                learning.get_scenario("other-owner", a["scenario"]["id"])
            self.assertEqual(error.exception.status_code, 404)
            with core.db() as conn:
                core._write_fact(
                    conn,
                    self.uid,
                    "prelim",
                    {
                        "allowed": True,
                        "status": "preliminary",
                        "text": "Early exploratory result",
                        "source": "owner",
                    },
                    1,
                )
                core._write_fact(
                    conn,
                    self.uid,
                    "disallowed",
                    {
                        "allowed": False,
                        "status": "confirmed",
                        "text": "Private result",
                        "source": "owner",
                    },
                    1,
                )
            changed = await learning.daily_plan(self.uid, "phd", "guided", 10, False)
            self.assertEqual(changed["scenario"]["allowedProfileFactIds"], ["prelim"])
            sent = called.await_args.args[3]["confirmedOrPreliminaryFacts"]
            self.assertEqual([f["status"] for f in sent], ["preliminary"])

    async def test_interview_planner_cannot_introduce_new_personal_claims(self):
        valid = learning.InterviewDraft(choices=[0, 1, 2], allowedFactIds=[])
        with patch.object(
            learning, "structured", AsyncMock(return_value=valid)
        ) as model:
            result = await learning.daily_plan(self.uid, "phd", "mock", 20, False)
        data = result["scenario"]
        menu = model.await_args.args[3]["questionMenu"]
        self.assertEqual(
            [s["questionEn"] for s in data["questionSeeds"][1:]],
            [menu[0][0], menu[1][1], menu[2][2]],
        )
        self.assertEqual(data["sourceType"], "generated_practice")
        forged = learning.InterviewDraft(
            choices=[0, 1, 2], allowedFactIds=["imaginary-supervisor"]
        )
        with patch.object(learning, "structured", AsyncMock(return_value=forged)):
            unpublished = await learning.daily_plan(self.uid, "phd", "mock", 20, True)
        self.assertEqual(unpublished["scenario"]["allowedProfileFactIds"], [])
        self.assertEqual(unpublished["scenario"]["sourceType"], "curated_practice")

    async def test_feedback_exact_quote_and_revisions_and_queue(self):
        aid = self.finished()
        context = practice.review_context(self.uid, aid)
        sid = context["segments"][0]["id"]
        practice.edit(aid, sid, practice.Edited(text="It helps me explore."), self.uid)
        draft = learning.ReportDraft.model_validate(
            {
                "strengths": [
                    {
                        "evidenceId": sid,
                        "original": "helps me explore",
                        "skill": "vocabulary",
                        "textZh": "动词表达了探索的目的。",
                    }
                ],
                "priorities": [
                    {
                        "evidenceId": sid,
                        "original": "It helps me explore.",
                        "skill": "coherence",
                        "explanationZh": "补充一个例子。",
                        "improvedEn": "It helps me explore new places.",
                        "retryPromptEn": "Give one example.",
                    }
                ],
                "nextObjectiveZh": "用一个事例解释选择。",
            }
        )
        called = AsyncMock(return_value=draft)
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-only"}),
            patch.object(learning, "structured", called),
        ):
            first = await learning.generate_feedback(aid, self.uid)
            second = await learning.generate_feedback(aid, self.uid)
        self.assertEqual(first, second)
        self.assertEqual(called.await_count, 1)
        self.assertEqual(
            called.await_args.args[3]["candidateExcerpts"][0]["text"],
            "It helps me explore.",
        )
        self.assertFalse(first["pronunciation"]["assessed"])
        item = learning.queue(self.uid)[0]
        self.assertEqual(item["attempt_id"], aid)
        self.assertEqual(
            item["due_date"],
            str(learning.today(core.get_settings(self.uid)) + timedelta(days=1)),
        )
        transfer = learning.transfer_review(item["id"], self.uid)
        self.assertEqual(transfer["reviewOf"], item["id"])
        self.assertNotEqual(transfer["topicId"], "map")
        self.assertIn("coherence", transfer["objectives"])
        self.assertIn(
            "helps me explore", learning.download_report(aid, self.uid).body.decode()
        )
        with self.assertRaises(HTTPException):
            learning.get_feedback("other-owner", aid)
        with core.db() as conn:
            conn.execute(
                "UPDATE review_items SET due_date='2000-01-01' WHERE id=?",
                (item["id"],),
            )
        next_item = learning.complete_review(item["id"], self.uid)
        self.assertEqual(next_item["step"], 1)
        self.assertEqual(learning.complete_review(item["id"], self.uid)["step"], 1)
        self.assertEqual(
            next_item["due_date"],
            str(learning.today(core.get_settings(self.uid)) + timedelta(days=3)),
        )

    async def test_post_report_correction_is_explicit_and_prior_version_survives(self):
        aid = self.finished("I need a mop.")
        context = practice.review_context(self.uid, aid)
        sid = context["segments"][0]["id"]

        def report(quote, task):
            return learning.ReportDraft.model_validate(
                {
                    "strengths": [],
                    "priorities": [
                        {
                            "evidenceId": sid,
                            "original": quote,
                            "skill": "vocabulary",
                            "explanationZh": "用细节说明物品用途。",
                            "improvedEn": quote,
                            "retryPromptEn": task,
                        }
                    ],
                    "nextObjectiveZh": "用例子说明用途。",
                }
            )

        model = AsyncMock(
            side_effect=[
                report("a mop", "Describe the mop."),
                report("a map", "Describe the map."),
            ]
        )
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-only"}),
            patch.object(learning, "structured", model),
        ):
            first = await learning.generate_feedback(aid, self.uid)
            practice.edit(aid, sid, practice.Edited(text="I need a map."), self.uid)
            stale = await learning.generate_feedback(aid, self.uid)
            self.assertTrue(stale["evidenceChanged"])
            self.assertEqual(stale["version"], first["version"])
            self.assertEqual(learning.queue(self.uid), [])
            self.assertIn(
                "转录已更新", learning.download_report(aid, self.uid).body.decode()
            )
            self.assertEqual(model.await_count, 1)
            refreshed = await learning.generate_feedback(
                aid, self.uid, use_corrections=True
            )
            self.assertFalse(refreshed["evidenceChanged"])
            self.assertEqual(refreshed["version"], 2)
            self.assertEqual(
                [r["prompt"] for r in learning.queue(self.uid)], ["Describe the map."]
            )
            self.assertEqual(
                await learning.generate_feedback(aid, self.uid, use_corrections=True),
                refreshed,
            )
        self.assertEqual(model.await_count, 2)
        with core.db() as conn:
            old = json.loads(
                conn.execute(
                    "SELECT payload FROM feedback_versions WHERE attempt_id=?", (aid,)
                ).fetchone()[0]
            )
        self.assertEqual(old["priorities"][0]["original"], "a mop")

    async def test_delete_while_reviewing_keeps_private_content_deleted(self):
        from server import main
        aid = self.finished("I use a map.")
        sid = practice.review_context(self.uid, aid)["segments"][0]["id"]
        draft = learning.ReportDraft.model_validate({
            "strengths":[{"evidenceId":sid, "original":"a map", "skill":"vocabulary", "textZh":"举例明确。"}],
            "priorities":[], "nextObjectiveZh":"介绍另一件物品。"})
        began, resume = asyncio.Event(), asyncio.Event()
        async def pending(*args):
            began.set()
            await resume.wait()
            return draft
        with patch.dict(os.environ,{"OPENAI_API_KEY":"fixture-only"}), patch.object(learning,"structured",pending):
            task = asyncio.create_task(learning.generate_feedback(aid,self.uid))
            await asyncio.wait_for(began.wait(),2)
            result = await main.erase_attempt(aid,self.uid)
            self.assertTrue(result["deleted"])
            resume.set()
            with self.assertRaises(HTTPException) as err:
                await task
            self.assertEqual(err.exception.status_code,404)
        with core.db() as c:
            for table in ("feedback", "feedback_versions", "review_items", "learning_jobs"):
                self.assertFalse(c.execute(f"SELECT 1 FROM {table} WHERE attempt_id=?", (aid,)).fetchone())

    async def test_answer_comparison_respects_scene_and_ownership(self):
        a = self.finished("I use a map.")
        b = self.finished("A map helps me find the station.")
        practice.create_attempt("other-user", "seed-ielts-map-guided")
        practice.create_attempt(self.uid, "seed-phd-advisor-guided")
        details = learning.answer_history(b, self.uid)
        self.assertEqual([r["id"] for r in details["related"]], [a])
        self.assertEqual(details["answers"][0]["condition"], "independent")
        self.assertIn("station", details["answers"][0]["text"])
        with self.assertRaises(HTTPException):
            learning.answer_history(b, "other-user")

    async def test_reject_foreign_and_fabricated_quotes_no_pronunciation_evidence(self):
        aid = self.finished()
        context = practice.review_context(self.uid, aid)
        sid = context["segments"][0]["id"]
        for quote_id, quote in [
            (sid, "One invented sentence."),
            ("another-attempt", "It help"),
            (sid, "  "),
        ]:
            draft = learning.ReportDraft.model_validate(
                {
                    "strengths": [
                        {
                            "evidenceId": quote_id,
                            "original": quote,
                            "skill": "grammar",
                            "textZh": "测试",
                        }
                    ],
                    "priorities": [],
                    "nextObjectiveZh": "测试",
                }
            )
            with self.assertRaises(HTTPException):
                learning.check_review(
                    draft, dict(context, attempt_id=aid), context["segments"]
                )
        # Same wording in an AI output cannot establish learner evidence.
        with self.assertRaises(HTTPException):
            learning.check_review(
                learning.ReportDraft.model_validate(
                    {
                        "strengths": [
                            {
                                "evidenceId": sid,
                                "original": "It help",
                                "skill": "grammar",
                                "textZh": "测试",
                            }
                        ],
                        "priorities": [],
                        "nextObjectiveZh": "测试",
                    }
                ),
                dict(context, attempt_id=aid),
                [{"id": sid, "role": "assistant", "text": "It help"}],
            )

    async def test_unfinished_or_empty_or_missing_key_no_fake_feedback(self):
        a = practice.create_attempt(self.uid, "seed-ielts-map-guided")
        with self.assertRaises(HTTPException) as unfinished:
            await learning.generate_feedback(a["id"], self.uid)
        self.assertEqual(unfinished.exception.status_code, 409)
        for text, status in [("   ", 422), ("I need a map.", 503)]:
            aid = self.finished(text)
            with self.assertRaises(HTTPException) as err:
                await learning.generate_feedback(aid, self.uid)
            self.assertEqual(err.exception.status_code, status)
            self.assertIsNone(learning.get_feedback(self.uid, aid))
        self.assertEqual(learning.queue(self.uid), [])

    async def test_sdk_request_and_settlement(self):
        requests = []

        def endpoint(request):
            self.assertEqual(request.url.path, "/v1/responses")
            body = json.loads(request.content)
            requests.append(body)
            self.assertTrue(body["text"]["format"]["strict"])
            self.assertFalse(body["store"])
            return httpx2.Response(
                200,
                json={
                    "id": "resp-fixture-1",
                    "object": "response",
                    "created_at": 0,
                    "model": "gpt-6-luna",
                    "status": "completed",
                    "output": [
                        {
                            "id": "msg-fixture",
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {
                                    "type": "output_text",
                                    "annotations": [],
                                    "text": '{"action":"clarify"}',
                                }
                            ],
                        }
                    ],
                    "usage": {
                        "input_tokens": 200,
                        "output_tokens": 15,
                        "total_tokens": 215,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens_details": {"reasoning_tokens": 0},
                    },
                },
            )

        def client(**kwargs):
            return AsyncOpenAI(
                base_url="https://unit-test.invalid/v1",
                **kwargs,
                http_client=httpx2.AsyncClient(
                    transport=httpx2.MockTransport(endpoint)
                ),
            )

        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-only"}),
            patch.object(learning, "AsyncOpenAI", client),
        ):
            action = await learning.recognize_intent(
                self.uid, "I told the bus driver to stop.", "part1"
            )
        self.assertEqual(action, "clarify")
        self.assertEqual(len(requests), 1)
        with core.db() as conn:
            ledger = conn.execute(
                "SELECT * FROM usage_ledger WHERE response_id='resp-fixture-1'"
            ).fetchone()
            self.assertEqual(
                (ledger["input_tokens"], ledger["output_tokens"], ledger["status"]),
                (200, 15, "estimated"),
            )

    async def test_deleted_records_and_generation_guard(self):
        plan = await learning.daily_plan(self.uid, "ielts", "guided", 20, False)
        scenario_id = plan["scenario"]["id"]
        learning.favorite(scenario_id, learning.Favorite(favorite=True), self.uid)
        with learning.generation_job(self.uid, "pending"):
            with core.db() as conn, self.assertRaises(HTTPException) as err:
                learning.delete_learning_records(conn, self.uid)
            self.assertEqual(err.exception.status_code, 409)
        with core.db() as conn:
            learning.delete_learning_records(conn, self.uid)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM favorite_scenarios").fetchone()[0], 0
            )
        self.assertEqual(len(learning.library(self.uid)), len(learning.SEEDS) * 2)
        with self.assertRaises(HTTPException):
            learning.get_scenario(self.uid, scenario_id)
