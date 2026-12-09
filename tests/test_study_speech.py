"""Local SDK contract tests. Audio packets and transcripts are fixtures."""

import asyncio
import base64
import io
import json
import os
import secrets
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from openai import AsyncOpenAI
from websockets.asyncio.server import serve

from server import core, learning, live, speech


class StudySpeechTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(
            os.environ,
            {
                "DATABASE_PATH": str(Path(self.folder.name) / "fixture.sqlite"),
                "OPENAI_API_KEY": "loopback-test",
                "NO_PROXY": "127.0.0.1",
                "no_proxy": "127.0.0.1",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        with core.db() as conn:
            core.init_core(conn)
            live.init_live(conn)
            learning.init_learning(conn)
            speech.init_speech(conn)
        self.responses = []
        self.requests = []
        self.sentence = "Could we meet after lunch?"
        self.transcript = self.sentence
        self.status = 200
        self.pcm = b"\x10\x00\xf0\xff" * 6000
        self.ws = await serve(self.synthesize, "127.0.0.1", 0)
        self.addAsyncCleanup(self.close_server)
        sdk = patch.object(speech, "AsyncOpenAI", self.client)
        sdk.start()
        self.addCleanup(sdk.stop)

    async def close_server(self):
        self.ws.close()
        await self.ws.wait_closed()

    def client(self, **kwargs):
        transport = httpx.MockTransport(self.transcribe)
        port = self.ws.sockets[0].getsockname()[1]
        return AsyncOpenAI(
            **kwargs,
            base_url="http://fixture.invalid/v1",
            websocket_base_url=f"ws://127.0.0.1:{port}/v1",
            http_client=httpx.AsyncClient(transport=transport),
        )

    async def synthesize(self, ws):
        self.assertTrue(ws.request.path.startswith("/v1/realtime?model="))
        command = json.loads(await ws.recv())
        self.assertEqual(command["type"], "response.create")
        response = command["response"]
        self.assertEqual(response["audio"]["output"]["format"]["rate"], 24_000)
        self.assertEqual(response["input"][0]["content"][0]["text"], self.sentence)
        self.responses.append(response)
        await ws.send(
            json.dumps(
                {
                    "type": "response.output_audio.delta",
                    "delta": base64.b64encode(self.pcm).decode(),
                }
            )
        )
        await ws.send(
            json.dumps(
                {
                    "type": "response.done",
                    "response": {
                        "id": secrets.token_hex(8),
                        "status": "completed",
                        "usage": {
                            "input_tokens": 30,
                            "output_tokens": 10,
                            "output_token_details": {"audio_tokens": 8},
                        },
                    },
                }
            )
        )

    async def transcribe(self, request):
        self.assertEqual(request.url.path, "/v1/audio/transcriptions")
        content = await request.aread()
        self.assertIn(b'filename="clip.wav"', content)
        self.assertNotIn(b'name="prompt"', content)
        self.assertIn(b"RIFF", content)
        self.assertIn(self.pcm, content)
        self.requests.append(content)
        data = (
            {"text": self.transcript}
            if self.status == 200
            else {"error": {"message": "test rejection"}}
        )
        return httpx.Response(
            self.status, json=data, headers={"x-request-id": secrets.token_hex(8)}
        )

    async def test_audio_round_trip_ownership_cache_and_speaker(self):
        a, again = await asyncio.gather(
            *[speech.render("a", self.sentence) for _ in range(2)]
        )
        self.assertEqual(a, again)
        self.assertEqual(len(self.responses), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(speech.audio(a.id, "a").body, a.wav)
        with wave.open(io.BytesIO(a.wav)) as wav:
            self.assertEqual(wav.getparams()[:4], (1, 2, 24000, 12000))
        with self.assertRaises(HTTPException) as err:
            speech.audio(a.id, "b")
        self.assertEqual(err.exception.status_code, 404)
        b = await speech.render("a", self.sentence, accent="uk", speaker="B")
        self.assertNotEqual(a.voice, b.voice)
        self.assertIn("British", self.responses[-1]["instructions"])
        self.assertEqual(b.duration, 0.5)
        with patch.object(speech, "openai_key", return_value=""):
            self.assertEqual(await speech.render("a", self.sentence), a)
        with core.db() as conn:
            ledger = conn.execute(
                "SELECT status, reserved_usd, cost_usd FROM usage_ledger"
            ).fetchall()
        self.assertEqual(len(ledger), 4)
        self.assertTrue(
            all(
                status == "estimated" and reserve == 0 and cost > 0
                for status, reserve, cost in ledger
            )
        )

    async def test_podcast_cleanup_preserves_preparation_cache(self):
        prep = await speech.render("a", self.sentence)
        a = await speech.render("a", self.sentence, namespace="podcast:one")
        b = await speech.render("a", self.sentence, namespace="podcast:two")
        with core.db() as conn:
            speech.erase_namespace(conn, "a", "podcast:one")
        self.assertEqual(speech.audio(prep.id, "a").body, prep.wav)
        self.assertEqual(speech.audio(b.id, "a").body, b.wav)
        with self.assertRaises(HTTPException):
            speech.audio(a.id, "a")

    async def test_discard_mismatch(self):
        self.transcript = "Could we meet before lunch?"
        with self.assertRaises(speech.TranscriptMismatch) as err:
            await speech.render("a", self.sentence)
        self.assertEqual(err.exception.status_code, 422)
        with core.db() as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM speech_clips").fetchone()[0], 0
            )

    async def test_verification_outage_keeps_private_wave_and_reuses_it(self):
        self.status = 429
        with self.assertRaises(HTTPException) as err:
            await speech.render("a", self.sentence)
        self.assertEqual(err.exception.status_code, 502)
        with core.db() as conn:
            ident, verified = conn.execute(
                "SELECT id, verified FROM speech_clips"
            ).fetchone()
        self.assertFalse(verified)
        with self.assertRaises(HTTPException):
            speech.audio(ident, "a")
        self.status = 200
        clip = await speech.render("a", self.sentence)
        self.assertEqual(ident, clip.id)
        self.assertEqual(len(self.responses), 1)
        self.assertEqual(len(self.requests), 2)

    async def test_zero_budget_prevents_remote_calls(self):
        with core.db() as conn:
            conn.execute("INSERT INTO settings VALUES(?,?)", ("a", '{"budget_usd":0}'))
        with self.assertRaises(HTTPException) as err:
            await speech.render("a", self.sentence)
        self.assertEqual(err.exception.status_code, 402)
        self.assertFalse(self.responses)
        self.assertFalse(self.requests)
