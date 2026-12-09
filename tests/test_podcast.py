"""Daily generation, evidence validation, billing and seekable dual-host PCM with isolated data."""

import asyncio
import io
import json
import os
import tempfile
import unittest
import wave
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException

from server import core, learning, live, speech
from server import podcast as p


def draft():
    sentence = "We missed the last bus and asked the woman across the street for another way home."
    return {
        "title": "The last bus home",
        "description": "两位朋友讨论错过末班车后的意外。",
        "sources": [],
        "turns": [
            {"speaker": "Emma" if i % 2 == 0 else "Alex", "text": sentence}
            for i in range(10)
        ],
    }


def clip(mark):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        f.writeframes(bytes([mark, 0]) * 24000 * 7)
    return SimpleNamespace(wav=buf.getvalue(), duration=7, id=str(mark))


class PodcastTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(
            os.environ,
            DATABASE_PATH=str(Path(tmp.name) / "practice.db"),
            OPENAI_API_KEY="local-fixture",
            PODCAST_SEARCH_USD_PER_CALL="0.01",
        )
        env.start()
        self.addCleanup(env.stop)
        with core.db() as c:
            core.init_core(c)
            learning.init_learning(c)
            live.init_live(c)
            p.init_podcast(c)
            speech.init_speech(c)

    async def asyncTearDown(self):
        await p.shutdown()

    async def test_daily_cache_pcm_seek_progress_deletion_and_owner(self):
        speakers = []

        async def render(uid, text, *, accent, speaker, namespace, verify):
            speakers.append(speaker)
            return clip(2 if speaker == "B" else 1)

        with (
            patch.object(
                p, "make_script", new=AsyncMock(return_value=draft())
            ) as script,
            patch.object(speech, "render", new=render),
        ):
            left, right = await asyncio.gather(p.daily("a"), p.daily("a"))
            self.assertEqual(left["id"], right["id"])
            eid = left["id"]
            if eid in p._jobs:
                await p._jobs[eid]
            item = p.detail(eid, "a")
            self.assertEqual(item["status"], "ready", item["error"])
            self.assertEqual(speakers, ["A", "B"] * 5)
            self.assertAlmostEqual(item["duration"], 71.8)
            self.assertEqual(item["turns"][1]["start"], 7.2)
            self.assertEqual(item["turns"][-1]["end"], item["duration"])
            self.assertEqual(p.audio(eid, "a", "bytes=0-3").body, b"RIFF")
            self.assertEqual(p.audio(eid, "a", "bytes=44-45").body, bytes([1, 0]))
            second = 44 + (7 * 24000 + p.PAUSE_FRAMES) * 2
            partial = p.audio(eid, "a", f"bytes={second}-{second + 1}")
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(partial.body, bytes([2, 0]))
            with self.assertRaises(HTTPException):
                p.audio(eid, "b", None)
            with self.assertRaises(HTTPException):
                p.delete(eid, "b")
            p.update_position(eid, p.Progress(position=37.4), "a")
            self.assertEqual(p.library("a")["episodes"][0]["position"], 37.4)
            self.assertEqual((await p.daily("a"))["id"], eid)
            script.assert_awaited_once()
            p.delete(eid, "a")
            self.assertEqual(p.library("a")["episodes"], [])
            self.assertEqual((await p.daily("a")).status_code, 204)
            with self.assertRaises(HTTPException):
                p.audio(eid, "a", None)

    async def test_retry_keeps_script_and_prevents_simultaneous_run(self):
        rendered = []
        request = p.Generate(channel="overheard", request_id=uuid4())

        async def render(uid, text, *, accent, speaker, namespace, verify):
            rendered.append(speaker)
            if len(rendered) == 3:
                raise HTTPException(503, "隔离的暂时性错误")
            return clip(1 if speaker == "A" else 2)

        with (
            patch.object(
                p, "make_script", new=AsyncMock(return_value=draft())
            ) as script,
            patch.object(speech, "render", new=render),
        ):
            item = await p.generate(request, "a")
            eid = item["id"]
            with self.assertRaises(HTTPException):
                p.delete(eid, "a")
            with core.db() as c, self.assertRaises(HTTPException):
                p.erase_podcasts(c, "a")
            with self.assertRaises(HTTPException):
                await p.generate(p.Generate(channel="tech", request_id=uuid4()), "a")
            await p._jobs[eid]
            self.assertEqual(p.detail(eid, "a")["completed"], 2)
            self.assertEqual(p.detail(eid, "a")["status"], "failed")
            await p.retry(eid, "a")
            await p.retry(eid, "a")
            await p._jobs[eid]
            script.assert_awaited_once()
            self.assertEqual((await p.generate(request, "a"))["status"], "ready")
            with core.db() as c:
                p.erase_podcasts(c, "b")
                self.assertEqual(
                    c.execute("SELECT count(*) FROM podcast_audio").fetchone()[0], 1
                )
                p.erase_podcasts(c, "a")
                self.assertEqual(
                    c.execute("SELECT count(*) FROM podcast_audio").fetchone()[0], 0
                )
                self.assertEqual(
                    c.execute("SELECT count(*) FROM podcast_episodes").fetchone()[0], 0
                )

    async def test_restart_offers_manual_retry_and_dates_follow_learner_timezone(self):
        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 8, 22, tzinfo=UTC).astimezone(tz)

        with core.db() as c:
            core.update_settings(c, "a", {"timezone": "Asia/Shanghai"})
            core.update_settings(c, "b", {"timezone": "America/New_York"})
        with patch.object(learning, "datetime", Frozen), patch.object(p, "_start"):
            cn = await p.daily("a")
            us = await p.daily("b")
            self.assertEqual((cn["date"], us["date"]), ("2026-12-09", "2026-12-08"))
            with core.db() as c:
                p.init_podcast(c)
            self.assertEqual((await p.daily("a"))["status"], "failed")
            self.assertEqual((await p.retry(cn["id"], "a"))["status"], "queued")

    async def test_budget_blocks_script_before_network(self):
        with core.db() as c:
            core.update_settings(c, "a", {"budget_usd": 0.01})
        with (
            patch.object(p, "AsyncOpenAI") as provider,
            patch.object(p, "publisher_story", new=AsyncMock(return_value=None)),
            self.assertRaises(HTTPException) as stopped,
        ):
            await p.make_script(
                "a", {"channel": "news", "day": "2026-12-08", "level": "standard"}
            )
        self.assertEqual(stopped.exception.status_code, 402)
        provider.assert_not_called()

    def test_each_sentence_is_a_seekable_cue(self):
        turns = [
            {"speaker": "Emma", "text": "Dr. Lee knows. Have you heard?"},
            {"speaker": "Alex", "text": "Yes!"},
        ]
        self.assertEqual(
            list(p._cues({"turns": turns})),
            [
                {"speaker": "Emma", "text": "Dr. Lee knows."},
                {"speaker": "Emma", "text": "Have you heard?"},
                {"speaker": "Alex", "text": "Yes!"},
            ],
        )

    async def test_news_requires_tool_urls_dates_and_publisher_metadata(self):
        day = "2026-12-08"
        url = "https://www.bbc.com/news/articles/current"
        script = draft()
        script["sources"] = [{"name": "BBC", "url": url, "date": "2026-12-07"}]
        output = [
            SimpleNamespace(
                type="web_search_call",
                status="completed",
                action=SimpleNamespace(sources=[SimpleNamespace(url=url)]),
            )
        ]
        parsed = p.Script.model_validate(script)
        with self.assertRaises(ValueError):
            p._validate(parsed, "news", day, [])
        p._validate(parsed, "news", day, output)
        with self.assertRaises(ValueError):
            p._validate(parsed, "news", "2027-01-01", output)

        async def metadata(req):
            self.assertEqual(str(req.url), url)
            return httpx.Response(
                200,
                text='<meta property="og:site_name" content="BBC News">'
                '<script type="application/ld+json">{"datePublished":"2026-12-07T12:00:00Z"}</script>',
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(metadata)) as client:
            src = await p.verify_article(client, script["sources"][0], "news", day)
            self.assertEqual(
                src, {"name": "BBC News", "url": url, "date": "2026-12-07"}
            )
            with self.assertRaises(ValueError):
                await p.verify_article(
                    client, dict(src, date="2026-11-01"), "news", day
                )

    async def test_publisher_article_is_grounded_and_attributed_without_search_charge(
        self,
    ):
        url = "https://www.nasa.gov/updates/observatory/"
        xml = (
            "<rss><channel><item><title>Observatory project</title><link>"
            + url
            + "</link><pubDate>Mon, 07 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        )
        page = (
            '<meta name="parsely-pub-date" content="2026-12-07"><meta property="og:site_name" content="NASA"><article><p>'
            + (
                "Researchers verified the telescope observations before releasing them. "
                * 5
            )
            + "</p></article>"
        )
        transport = httpx.MockTransport(
            lambda req: httpx.Response(200, text=page if str(req.url) == url else xml)
        )
        client = httpx.AsyncClient(transport=transport)
        with patch.object(p.httpx, "AsyncClient", return_value=client):
            story = await p.publisher_story("tech", "2026-12-08", [])
        self.assertEqual(
            story["source"], {"name": "NASA", "url": url, "date": "2026-12-07"}
        )
        result = SimpleNamespace(
            id="local-fixture",
            status="completed",
            output=[],
            output_text=json.dumps(draft()),
            usage=SimpleNamespace(input_tokens=500, output_tokens=1000),
        )
        create = AsyncMock(return_value=result)
        manager = AsyncMock()
        manager.__aenter__.return_value = SimpleNamespace(
            responses=SimpleNamespace(create=create)
        )
        with (
            patch.object(p, "AsyncOpenAI", return_value=manager),
            patch.object(p, "publisher_story", new=AsyncMock(return_value=story)),
        ):
            produced = await p.make_script(
                "a", {"day": "2026-12-08", "level": "standard", "channel": "tech"}
            )
        self.assertEqual(produced["sources"], [story["source"]])
        self.assertIn(story["excerpt"], create.await_args.kwargs["input"])
        self.assertNotIn("tools", create.await_args.kwargs)
        with core.db() as c:
            self.assertEqual(
                c.execute(
                    "SELECT count(*) FROM usage_ledger WHERE kind='podcast_web_search'"
                ).fetchone()[0],
                0,
            )

    async def test_podcast_requests_audio_without_transcript_verification(self):
        render = AsyncMock(return_value=clip(1))
        with (
            patch.object(speech, "render", new=render),
            patch.object(p, "make_script", new=AsyncMock(return_value=draft())),
        ):
            ep = await p.generate(p.Generate(channel="life", request_id=uuid4()), "a")
            await p._jobs[ep["id"]]
        self.assertGreater(render.await_count, 0)
        self.assertTrue(all(call.kwargs["verify"] is False for call in render.await_args_list))
        self.assertEqual(p.detail(ep["id"], "a")["status"], "ready")

    async def test_script_uses_required_search_and_separate_tool_charge(self):
        script = draft()
        url = "https://apnews.com/article/topic"
        script["sources"] = [{"name": "AP", "url": url, "date": "2026-12-08"}]
        output = [
            SimpleNamespace(
                type="web_search_call",
                status="completed",
                action=SimpleNamespace(sources=[SimpleNamespace(url=url)]),
            )
        ]
        create = AsyncMock(
            return_value=SimpleNamespace(
                id="response-fixture",
                status="completed",
                usage=SimpleNamespace(input_tokens=218, output_tokens=730),
                output=output,
                output_text=json.dumps(script),
            )
        )
        cm = AsyncMock()
        cm.__aenter__.return_value = SimpleNamespace(
            responses=SimpleNamespace(create=create)
        )
        with (
            patch.object(p, "AsyncOpenAI", return_value=cm),
            patch.object(p, "publisher_story", new=AsyncMock(return_value=None)),
            patch.object(
                p, "verify_article", new=AsyncMock(return_value=script["sources"][0])
            ),
        ):
            result = await p.make_script(
                "a", {"channel": "news", "day": "2026-12-08", "level": "standard"}
            )
        self.assertEqual(result["title"], script["title"])
        args = create.await_args.kwargs
        self.assertEqual(args["tool_choice"], "required")
        self.assertEqual(args["max_tool_calls"], 3)
        with core.db() as c:
            rows = {r["kind"]: dict(r) for r in c.execute("SELECT * FROM usage_ledger")}
        self.assertEqual(rows["podcast_web_search"]["cost_usd"], 0.01)
        self.assertEqual(rows["podcast_script"]["input_tokens"], 218)
