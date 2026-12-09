"""Exercise the reader lifecycle with isolated text and speech provider fixtures."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from server import core, database, learning, practice, preparation


def reader(edition):
    return preparation.Reader(
        phrases=[f"expression {edition} {i}" for i in range(5)],
        sentences=[f"I would consider option {i}." for i in range(5)],
        passages=[f"A short passage about topic {i}." for i in range(3)],
    )


class ReaderTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, DATABASE_PATH=str(Path(temp.name) / "app.db"))
        env.start()
        self.addCleanup(env.stop)
        database.initialize()
        self.uid = "reader-owner"
        self.sid = "seed-ielts-map-guided"

    async def test_open_cache_concurrent_regeneration_and_original_live_context(self):
        drafts = AsyncMock(side_effect=[reader("first"), reader("second")])
        async def request(previous=None):
            return await preparation.generate(self.sid, preparation.Generate(previous_revision=previous), self.uid)

        with patch.object(learning, "structured", drafts):
            self.assertIsNone(preparation.read(self.sid, self.uid)["preparation"])
            initial, concurrent = await asyncio.gather(request(), request())
            self.assertEqual(initial, concurrent)
            self.assertEqual(drafts.await_count, 1)
            self.assertEqual([i["kind"] for i in initial["preparation"]["items"]],
                             ["phrase"] * 5 + ["sentence"] * 5 + ["passage"] * 3)
            attempt = practice.create_attempt(self.uid, self.sid, preparation_revision=1)
            second, replayed = await asyncio.gather(request(1), request(1))
            self.assertEqual(second, replayed)
            self.assertEqual(second["preparation"]["revision"], 2)
            self.assertEqual(preparation.read(self.sid, self.uid), second)
            self.assertEqual(drafts.await_count, 2)
        prompt = practice.live_instructions(self.uid, attempt["id"])
        self.assertIn("expression first 0", prompt)
        self.assertNotIn("expression second 0", prompt)
        skipped = practice.create_attempt(self.uid, self.sid)
        self.assertNotIn("speaking_preparation", practice.live_instructions(self.uid, skipped["id"]))
        with self.assertRaises(HTTPException):
            practice.create_attempt("other", self.sid, preparation_revision=1)
        self.assertIsNone(preparation.read(self.sid, "other")["preparation"])

    async def test_audio_reads_saved_item_and_requires_active_consent(self):
        sid = learning.library(self.uid, "phd", "guided")[0]["id"]
        def set_fact(version, allowed):
            with core.db() as conn:
                core._write_fact(conn, self.uid, "consented",
                                 {"text": "I work with archival records.", "status": "confirmed", "allowed": allowed}, version)
        set_fact(1, True)
        with patch.object(learning, "structured", new=AsyncMock(return_value=reader("consented"))) as draft:
            await preparation.generate(sid, preparation.Generate(), self.uid)
            self.assertEqual(draft.await_args.args[3]["permittedFacts"][0]["id"], "consented")
        attempt = practice.create_attempt(self.uid, sid, preparation_revision=1)
        body = preparation.AudioRequest(revision=1, index=12, accent="uk")
        audio = AsyncMock(return_value=SimpleNamespace(id="test-clip", duration=4.5, voice="nova"))
        with patch.object(preparation.speech, "render", audio):
            clip = await preparation.audio(sid, body, self.uid)
            self.assertEqual(clip["url"], "/api/speech/test-clip.wav")
            audio.assert_awaited_once_with(self.uid, "A short passage about topic 2.", accent="uk")
            set_fact(2, False)
            self.assertIsNone(preparation.read(sid, self.uid)["preparation"])
            with self.assertRaises(HTTPException):
                await preparation.audio(sid, body, self.uid)
            self.assertEqual(audio.await_count, 1)
        self.assertNotIn("speaking_preparation", practice.live_instructions(self.uid, attempt["id"]))
        with self.assertRaises(HTTPException):
            practice.create_attempt(self.uid, sid, preparation_revision=1)
        with self.assertRaises(ValidationError):
            preparation.AudioRequest(revision=1, index=13)
        with self.assertRaises(ValidationError):
            preparation.AudioRequest(revision=1, index=0, text="arbitrary TTS")

    async def test_cached_metadata_and_direct_wav_preserve_word_verification(self):
        from server import speech
        fixture=speech._wave(b"\0\0"*24000)
        async def generate_audio():
            return await preparation.audio_bytes(self.sid,preparation.AudioRequest(revision=1,index=0),self.uid)
        with patch.object(learning,"structured",AsyncMock(return_value=reader("audio"))):
            await preparation.generate(self.sid,preparation.Generate(),self.uid)
        self.assertEqual(preparation.read(self.sid,self.uid)["preparation"]["verifiedAudio"],[])
        with self.assertRaises(HTTPException) as err:
            preparation.cached_audio(self.sid,1,0,self.uid)
        self.assertEqual(err.exception.status_code,404)
        synth=AsyncMock(return_value=fixture)
        verify=AsyncMock(side_effect=["expression audio 0","an incorrect sentence"])
        with patch.object(speech,"openai_key",return_value="fixture-only"),patch.object(speech,"_synthesize",synth),patch.object(speech,"_transcribe",verify):
            a,b=await asyncio.gather(generate_audio(),generate_audio())
            self.assertEqual(a.body,fixture)
            self.assertEqual(b.body,fixture)
            self.assertEqual(preparation.read(self.sid,self.uid)["preparation"]["verifiedAudio"],[0])
            for _ in range(2):
                self.assertEqual(preparation.cached_audio(self.sid,1,0,self.uid).body,fixture)
            self.assertEqual((synth.await_count,verify.await_count),(1,1))
            with self.assertRaises(HTTPException):
                await preparation.audio_bytes(self.sid,preparation.AudioRequest(revision=1,index=1),self.uid)
            with self.assertRaises(HTTPException):
                preparation.cached_audio(self.sid,1,1,self.uid)
            with self.assertRaises(HTTPException):
                preparation.cached_audio(self.sid,1,0,"other")
            self.assertEqual(preparation.read(self.sid,self.uid)["preparation"]["verifiedAudio"],[0])

    async def test_failed_generation_can_retry_and_keeps_previous_edition(self):
        async def request(version=None):
            return await preparation.generate(self.sid, preparation.Generate(previous_revision=version), self.uid)

        drafts = [reader("old"), HTTPException(503, "isolated outage"), reader("new")]
        with patch.object(learning, "structured", new=AsyncMock(side_effect=drafts)):
            initial = await request()
            with self.assertRaises(HTTPException):
                await request(1)
            self.assertEqual(preparation.read(self.sid, self.uid), initial)
            self.assertEqual((await request(1))["preparation"]["revision"], 2)
        with core.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM learning_jobs").fetchone()[0], 0)
