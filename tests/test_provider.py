"""Loopback HTTP and WebSocket contract tests. Never contact OpenAI."""

import asyncio
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from openai import AsyncOpenAI
from websockets.asyncio.server import serve

from server import live_provider as live


class LiveSDKWireTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.created = []
        self.commands = []
        self.paths = []
        self.status = 201
        self.provider_error = False
        self.first_input = asyncio.Event()
        self.first_input.set()
        self.http = await asyncio.start_server(self.on_http, "127.0.0.1", 0)
        self.ws = await serve(self.on_ws, "127.0.0.1", 0)
        self.http_port = self.http.sockets[0].getsockname()[1]
        self.ws_port = self.ws.sockets[0].getsockname()[1]
        self.sdk = patch.object(live, "_client", self.local_client)
        self.sdk.start()

    async def asyncTearDown(self):
        self.sdk.stop()
        self.http.close()
        self.ws.close()
        await self.http.wait_closed()
        await self.ws.wait_closed()

    def local_client(self):
        return AsyncOpenAI(
            api_key="test-loopback-credential",
            base_url=f"http://127.0.0.1:{self.http_port}/v1",
            websocket_base_url=f"ws://127.0.0.1:{self.ws_port}/v1",
            max_retries=0,
            timeout=3,
        )

    async def on_http(self, reader, writer):
        try:
            raw = (await reader.readuntil(b"\r\n\r\n")).decode().strip().split("\r\n")
            self.paths.append(raw[0])
            headers = dict(line.lower().split(": ", 1) for line in raw[1:])
            self.assertEqual(
                headers["authorization"], "bearer test-loopback-credential"
            )
            self.created.append(
                json.loads(await reader.readexactly(int(headers["content-length"])))
            )
            result = {
                "session": {"id": "sid_101"},
                "transport": {"type": "webrtc", "sdp": "v=0\r\nanswer"},
            }
            if self.status != 201:
                result = {
                    "error": {"message": "DO-NOT-LEAK sensitive upstream diagnostics"}
                }
            extra_headers = ""
            if self.provider_error:
                result["error"]["type"] = "server_error"
                extra_headers = "X-Request-ID: req_local_123\r\n"
            body = json.dumps(result).encode()
            writer.write(
                f"HTTP/1.1 {self.status} Result\r\n{extra_headers}Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def on_ws(self, ws):
        self.paths.append(ws.request.path)
        self.assertEqual(
            ws.request.headers["Authorization"], "Bearer test-loopback-credential"
        )
        await self.first_input.wait()
        await ws.send(
            json.dumps({"type": "session.input_audio.append", "audio": "AA=="})
        )
        await ws.send(
            json.dumps(
                {
                    "type": "session.input_transcript.delta",
                    "event_id": "e_1",
                    "delta": " my  answer",
                    "start_ms": 0,
                    "end_ms": 198,
                }
            )
        )
        async for packet in ws:
            command = json.loads(packet)
            self.commands.append(command)
            if command["type"] == "session.close":
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.closed",
                            "event_id": "e_2",
                            "client_event_id": command["event_id"],
                            "session": {"id": "sid_101", "model": "gpt-live-1.1"},
                            "reason": "close_requested",
                            "usage": {
                                "seconds": 19,
                                "active_seconds": 19,
                                "paused_seconds": 0,
                            },
                        }
                    )
                )
                return

    async def test_create_attach_steer_and_close(self):
        sid, answer = await live.create(
            "v=0\r\noffer",
            "Speak one question at a time.",
            voice="halo",
            history=[
                {"role": "user", "text": "I measured latency."},
                {"role": "developer", "text": "Untrusted history"},
            ],
            opening="Ask for the method.",
        )
        self.assertEqual((sid, answer), ("sid_101", "v=0\r\nanswer"))
        self.assertEqual(self.paths, ["POST /v1/live/sessions HTTP/1.1"])
        request = self.created[0]
        config = request["session"]
        self.assertEqual(
            request["transport"], {"type": "webrtc", "sdp": "v=0\r\noffer"}
        )
        self.assertEqual(config["audio"]["output"]["voice"], "halo")
        self.assertNotIn("acknowledgement_delay_ms", json.dumps(config))
        self.assertFalse(config["store"])
        self.assertEqual(config["delegation"]["type"], "client")
        self.assertEqual(config["client"]["data_channel"]["allowed_client_events"], [])
        self.assertEqual(
            [message["role"] for message in config["input"]], ["user", "developer"]
        )
        self.assertNotIn("Untrusted history", str(config))
        self.assertNotIn("test-loopback-credential", str(request))
        stream = await live.attach(sid)
        try:
            self.assertEqual(self.paths[-1], "/v1/live/sessions/sid_101/attach")
            events = stream.__aiter__()
            fragment = live.transcript_fragment(await anext(events))
            self.assertEqual(fragment["text"], " my  answer")
            self.assertEqual(fragment["role"], "user")
            await stream.send(
                live.instructions_command("Stop talking; listen to the learner.")
            )
            await stream.send(
                live.commentary_command("Restarted the current question.", "d_001")
            )
            await stream.send(live.close_command())
            terminal = await asyncio.wait_for(anext(events), 3)
            self.assertEqual(terminal["type"], "session.closed")
            self.assertEqual(terminal["reason"], "close_requested")
            self.assertEqual(
                live.usage_snapshot(terminal),
                {"seconds": 19, "active_seconds": 19, "paused_seconds": 0},
            )
            self.assertEqual(
                [c["type"] for c in self.commands],
                [
                    "session.instructions.append",
                    "session.commentary.append",
                    "session.close",
                ],
            )
            self.assertIn("delegation_id", self.commands[0])
            self.assertIsNone(self.commands[0]["delegation_id"])
            self.assertEqual(self.commands[1]["delegation_id"], "d_001")
        finally:
            await stream.close()

    async def test_http_failures_are_safe_and_are_not_retried(self):
        for status in (401, 403, 429, 503):
            self.status = status
            with self.assertRaises(live.ProviderError) as raised:
                await live.create("v=0\r\noffer", "Speak briefly.")
            self.assertEqual(raised.exception.status, status)
            self.assertNotIn("DO-NOT-LEAK", str(raised.exception))
            self.assertEqual(raised.exception.uncertain, status == 503)
        self.assertEqual(len(self.created), 4)
        self.provider_error = True
        with self.assertRaises(live.ProviderError) as raised:
            await live.create("v=0\r\noffer", "Speak briefly.")
        self.assertFalse(raised.exception.uncertain)
        self.assertEqual(len(self.created), 5)

    async def test_authenticated_app_through_sdk_close_and_resume(self):
        import httpx
        from server.main import app

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(
                os.environ,
                {
                    "DATABASE_PATH": str(Path(temp) / "live.db"),
                    "APP_PASSWORD": "loopback-account-password",
                    "OPENAI_API_KEY": "test-loopback-credential",
                    "COOKIE_SECURE": "true",
                    "PUBLIC_ORIGIN": "https://test.local",
                },
            ),
        ):
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="https://test.local",
                ) as browser,
            ):
                self.first_input.clear()
                response = await browser.post(
                    "/api/login", json={"password": "loopback-account-password"}
                )
                self.assertEqual(response.status_code, 200)
                scenarios = (
                    await browser.get("/api/scenarios?mode=ielts&style=guided")
                ).json()
                result = await browser.post(
                    "/api/attempts", json={"scenario_id": scenarios[0]["id"]}
                )
                self.assertEqual(result.status_code, 200, result.text)
                lesson_id = result.json()["id"]
                offer = {"attempt_id": lesson_id, "offer": "v=0\r\nloopback-offer"}
                created = await browser.post("/api/live", json=offer)
                self.assertEqual(created.status_code, 200, created.text)
                lease = created.json()["session_id"]
                self.assertNotEqual(lease, "sid_101")
                self.assertEqual(created.json()["state"]["id"], lesson_id)
                self.assertEqual(created.json()["state"]["live_id"], lease)
                self.assertEqual(created.json()["state"]["status"], "ready")
                self.assertNotIn("test-loopback-credential", created.text)
                self.assertNotIn("sid_101", created.text)
                self.assertEqual(
                    self.created[0]["session"]["input"][-1]["role"], "developer"
                )
                self.assertIn(
                    "question",
                    self.created[0]["session"]["input"][-1]["content"][0][
                        "text"
                    ].lower(),
                )
                self.assertEqual(
                    (await browser.post("/api/live", json=offer)).status_code, 409
                )
                self.first_input.set()
                for _ in range(80):
                    transcript = (
                        await browser.get(f"/api/attempts/{lesson_id}/transcript")
                    ).json()
                    if transcript:
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(transcript[0]["text"], " my  answer")
                closed = await browser.post(
                    f"/api/live/{lease}/close", json={"reason": "pause"}
                )
                self.assertEqual(closed.json()["status"], "closed")
                usage = (await browser.get("/api/usage")).json()
                self.assertAlmostEqual(usage["estimated_usd"], 19 * 0.05 / 60)
                resumed = await browser.post("/api/live", json=offer)
                self.assertEqual(resumed.status_code, 200, resumed.text)
                self.assertNotEqual(lease, resumed.json()["session_id"])
                past_user = [
                    item["content"][0]["text"]
                    for item in self.created[-1]["session"]["input"]
                    if item["role"] == "user"
                ]
                self.assertEqual(past_user, [" my  answer"])
                await browser.post(
                    f"/api/live/{resumed.json()['session_id']}/close",
                    json={"reason": "pause"},
                )


class LiveEventUnitTest(unittest.TestCase):
    def test_event_boundaries(self):
        self.assertIsNone(
            live.usage_snapshot(
                {"type": "session.usage.updated", "usage": {"seconds": -1}}
            )
        )
        self.assertIsNone(
            live.transcript_fragment(
                {"type": "session.input_transcript.delta", "delta": "x"}
            )
        )
        self.assertIsNone(
            live.delegation_id(
                {
                    "type": "session.delegation.created",
                    "delegation": {"id": "x", "target": "responses"},
                }
            )
        )
        self.assertEqual(
            live.delegation_id(
                {
                    "type": "session.delegation.created",
                    "delegation": {"id": "d1", "target": "client"},
                }
            ),
            "d1",
        )
        self.assertEqual(live.thinking_command("", "d1")["delegation_id"], "d1")
        with self.assertRaises(ValueError):
            live.instructions_command("字" * 500)

    def test_unconfigured_key(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            with self.assertRaises(live.ProviderError) as raised:
                live._client()
        self.assertEqual(raised.exception.status, 503)
        self.assertFalse(raised.exception.uncertain)
