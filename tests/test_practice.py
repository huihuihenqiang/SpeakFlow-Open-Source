"""Exercise application state and supplied transcript events without a microphone or provider."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from server import core, learning, practice as p


class PracticeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, DATABASE_PATH=str(Path(tmp.name) / "lesson.db"))
        env.start()
        self.addCleanup(env.stop)
        self.now = 1_000_000
        clock = patch.object(p.time, "time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        with core.db() as c:
            core.init_core(c)
            p.init_practice(c)
            learning.init_learning(c)
            self.sid = c.execute(
                "SELECT id FROM scenarios WHERE style='mock' AND mode='ielts'"
            ).fetchone()[0]
        self.uid = "owner"
        self.aid = p.create_attempt(self.uid, self.sid)["id"]
        self.lid = "lease-A"

    def snap(self):
        return p.state(self.uid, self.aid)

    def ready(self, *, bind=True):
        if bind:
            p.bind_live(self.uid, self.aid, self.lid)
        return p.live_ready(self.uid, self.aid, self.lid, self.snap()["version"])

    def act(self, name, *, op=None):
        return p.apply_action(
            self.uid, self.aid, name, op or p._id(), self.snap()["version"]
        )

    def event(self, role, eid, value, start=0):
        p.ingest(
            self.uid,
            self.aid,
            self.lid,
            dict(
                type=f"session.{role}_transcript.delta",
                event_id=eid,
                delta=value,
                start_ms=start,
                end_ms=start + 50,
            ),
        )

    def due(self):
        s = self.snap()
        self.assertTrue(s["clock_running"])
        self.now += s["remaining_seconds"]
        return p.tick(self.uid, self.aid)

    def long_turn(self):
        self.ready()
        self.assertEqual(self.due()["gate"], "prep")
        self.ready(bind=False)
        self.assertEqual(self.due()["gate"], "monologue")
        self.ready(bind=False)

    def rotate(self):
        old = self.lid
        p.live_lost(self.uid, self.aid, old, "rotate")
        self.lid += "-new"
        return self.ready()

    def test_long_turn_waits_for_microphone_and_never_uses_silent_gaps(self):
        initial = self.ready()
        self.assertEqual(initial["remaining_seconds"], 270)
        prep = self.due()
        self.assertFalse(prep["input_enabled"])
        self.assertFalse(prep["clock_running"])
        self.now += 6
        self.assertEqual(self.ready(bind=False)["remaining_seconds"], 60)
        self.event("input", "prep-leak", "noise before mic disabled")
        monologue = self.due()
        self.now += 22
        self.assertFalse(
            p.live_ready(self.uid, self.aid, self.lid, prep["version"])["clock_running"]
        )
        self.assertEqual(self.ready(bind=False)["remaining_seconds"], 120)
        self.event("input", "a", " I I")
        self.now += 35
        self.assertEqual(p.tick(self.uid, self.aid)["gate"], "monologue")
        self.event("output", "b", "Let's move on!")
        self.event("input", "c", " think.")
        tape = p.transcript(self.aid, self.uid)
        self.assertEqual(tape[0]["playback"], "input_disabled")
        self.assertEqual(tape[2]["playback"], "not_played")
        self.assertEqual(
            [x["text"] for x in p.live_history(self.uid, self.aid)], [" I I", " think."]
        )
        end = self.due()
        self.assertEqual(
            (end["stage"], end["transport"], end["monologue_seconds"]),
            ("followup", "rotate", 120),
        )
        self.assertFalse(end["clock_running"])
        self.event("input", "tail", " Earlier clause.")
        self.assertEqual(
            p.transcript(self.aid, self.uid)[-1]["question_attempt_id"],
            monologue["question_attempt_id"],
        )
        self.rotate()
        self.assertEqual(self.snap()["stage"], "followup")

    def test_hint_freezes_effective_long_turn_and_rotates_before_sound(self):
        self.long_turn()
        self.now += 43
        old = self.snap()
        hint = self.act("request_hint")
        self.assertEqual(
            (hint["gate"], hint["transport"], hint["remaining_seconds"]),
            ("hint", "rotate", 77),
        )
        self.assertTrue(hint["assisted"])
        self.assertEqual(hint["question_attempt_id"], old["question_attempt_id"])
        self.now += 30
        self.rotate()
        self.now += 20
        self.assertEqual(self.snap()["remaining_seconds"], 77)
        self.assertIn("keyword", p.live_opening(self.uid, self.aid))
        resume = self.act("resume_monologue")
        self.assertFalse(resume["clock_running"])
        self.ready(bind=False)
        self.now += 9
        end = self.act("monologue_done")
        self.assertEqual((end["monologue_seconds"], end["stage"]), (52, "followup"))

    def test_question_retry_same_lesson_same_clock_and_idempotent(self):
        first = self.ready()
        self.event("output", "first", "What did you learn?")
        self.event("input", "u0", "Some maths.")
        self.act("opening")
        self.now += 20
        prev = self.snap()
        nextq = self.act("retry_question", op="retry-one")
        self.assertEqual(nextq["stage_index"], first["stage_index"])
        self.assertEqual(nextq["current_question"], "What did you learn?")
        self.assertEqual(nextq["deadline"], first["deadline"])
        self.assertEqual(nextq["live_id"], first["live_id"])
        self.assertNotEqual(nextq["question_attempt_id"], first["question_attempt_id"])
        dup = p.apply_action(
            self.uid, self.aid, "retry_question", "retry-one", prev["version"]
        )
        self.assertFalse(dup["changed"])
        with self.assertRaises(HTTPException):
            p.apply_action(
                self.uid, self.aid, "finish_practice", "a-late-click", prev["version"]
            )
        self.event("input", "u1", "Statistics.")
        self.event("output", "ask", "What made it difficult?")
        self.event("input", "u2", "It was abstract.")
        c = p.review_context(self.uid, self.aid)
        self.assertEqual(
            [(q["attempt_index"], q["assistance_used"]) for q in c["questions"]],
            [(1, "assisted"), (2, "assisted"), (1, "independent")],
        )
        self.assertEqual(c["questions"][-1]["question_text"], "What made it difficult?")
        twin = p.create_attempt(self.uid, self.sid)
        self.assertNotEqual(twin["id"], self.aid)
        self.assertEqual(twin["scenario"]["version"], first["scenario"]["version"])

    def test_floor_release_requires_new_binding_and_discards_old_output(self):
        initial = self.ready()
        self.event("output", "x", "One explanation")
        floor = self.act("floor")
        self.assertTrue(floor["input_enabled"])
        self.assertGreater(floor["output_epoch"], initial["output_epoch"])
        self.event("output", "tail", " continues.")
        self.event("input", "interject", "I meant a different project.")
        self.assertEqual(
            [s["playback"] for s in p.transcript(self.aid, self.uid)],
            ["interrupted", "not_played", "captured"],
        )
        release = self.act("release_floor")
        self.assertEqual(release["transport"], "rotate")
        self.assertEqual(
            p.live_history(self.uid, self.aid),
            [{"role": "user", "text": "I meant a different project."}],
        )
        with self.assertRaises(HTTPException):
            p.bind_live(self.uid, self.aid, "additional")
        self.event("output", "late", " stale ending")
        old = self.lid
        self.rotate()
        p.ingest(
            self.uid,
            self.aid,
            old,
            dict(type="session.input_transcript.delta", event_id="stale", delta="old"),
        )
        self.assertEqual(p.transcript(self.aid, self.uid)[-1]["playback"], "not_played")

    def test_duplicate_deltas_whitespace_revision_ownership_and_cascade(self):
        self.ready()
        self.event("input", "e1", "I I", 0)
        self.event("input", "e1", "I I", 0)
        self.event("input", "e2", "   study", 50)
        tapes = p.transcript(self.aid, self.uid)
        self.assertEqual(len(tapes), 1)
        original = tapes[0]
        self.assertEqual(
            (original["original"], original["start_ms"], original["end_ms"]),
            ("I I   study", 0, 100),
        )
        p.edit(self.aid, original["id"], p.Edited(text="I I studied"), self.uid)
        fixed = p.review_context(self.uid, self.aid)["segments"][0]
        self.assertEqual(
            (fixed["original"], fixed["text"]), ("I I   study", "I I studied")
        )
        with self.assertRaises(HTTPException):
            p.state("wrong-user", self.aid)
        with self.assertRaises(HTTPException):
            p.edit(self.aid, original["id"], p.Edited(text="wrong"), "wrong-user")
        with core.db() as c:
            self.assertEqual(
                [
                    r[0]
                    for r in c.execute(
                        "SELECT delta FROM transcript_events ORDER BY rowid"
                    )
                ],
                ["I I", "   study"],
            )
            c.execute("DELETE FROM practice_attempts WHERE id=?", (self.aid,))
            for table in (
                "transcript_events",
                "transcript_segments",
                "transcript_revisions",
                "question_attempts",
            ):
                self.assertEqual(
                    c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )

    def test_pause_freezes_clock_before_billable_close_and_flags_interruption(self):
        self.ready()
        self.now += 13
        stopped = p.stop_clock(self.uid, self.aid, self.lid, "hidden")
        self.assertEqual(stopped["elapsed_seconds"], 13)
        self.now += 37
        self.assertFalse(p.live_ready(self.uid, self.aid, self.lid)["clock_running"])
        self.assertEqual(self.snap()["remaining_seconds"], 257)
        p.live_lost(self.uid, self.aid, self.lid, "hidden")
        self.now += 100
        self.lid = "fresh"
        resumed = self.ready()
        self.assertTrue(resumed["interrupted"])
        self.assertTrue(resumed["delivery_uncertain"])
        self.assertEqual(resumed["remaining_seconds"], 257)

    def test_full_mock_and_missing_speech_have_different_completion(self):
        self.ready()
        self.event("input", "part1", "I live in a small town.")
        self.due()
        self.ready(bind=False)
        self.due()
        self.ready(bind=False)
        self.event("input", "long", "There is a library in my town.")
        self.due()
        self.rotate()
        self.event("input", "followup", "Yes, quite often.")
        self.due()
        self.event("input", "discussion", "Public services can make a difference.")
        end = self.due()
        self.assertEqual(
            (end["elapsed_seconds"], end["completion"], end["status"]),
            (750, "complete", "finished"),
        )
        aid2 = p.create_attempt(self.uid, self.sid)["id"]
        incomplete = p.apply_action(self.uid, aid2, "finish_practice", "end", 1)
        self.assertEqual(incomplete["completion"], "partial")

    def test_intent_uses_only_received_input_at_or_before_delegation_offset(self):
        self.ready()
        self.event("input", "one", "I would like a hint.", 500)
        self.event("input", "two", "Never mind.", 800)
        self.assertEqual(
            p.recent_input(self.uid, self.aid, self.lid, 590), "I would like a hint."
        )
        self.assertEqual(p.recent_input(self.uid, self.aid, self.lid, 30000), "")
        self.assertEqual(p.recent_input(self.uid, self.aid, "wrong", 590), "")

    def test_preliminary_consent_is_versioned_and_can_be_revoked(self):
        with core.db() as c:
            phd = c.execute(
                "SELECT id FROM scenarios WHERE mode='phd' LIMIT 1"
            ).fetchone()[0]
            core._write_fact(
                c,
                self.uid,
                "draft",
                {
                    "text": "Private name",
                    "source": "resume",
                    "allowed": True,
                    "status": "draft",
                },
                1,
            )
            core._write_fact(
                c,
                self.uid,
                "result",
                {
                    "text": "The pilot is promising",
                    "source": "notes",
                    "allowed": True,
                    "status": "preliminary",
                },
                1,
            )
        aid = p.create_attempt(self.uid, phd)["id"]
        instr = p.live_instructions(self.uid, aid)
        self.assertIn("The pilot is promising", instr)
        self.assertIn('"status": "preliminary"', instr)
        self.assertNotIn("Private name", instr)
        with core.db() as c:
            core._write_fact(
                c,
                self.uid,
                "result",
                {
                    "text": "The pilot is promising",
                    "source": "notes",
                    "allowed": False,
                    "status": "preliminary",
                },
                2,
            )
        self.assertNotIn("The pilot is promising", p.live_instructions(self.uid, aid))


if __name__ == "__main__":
    unittest.main()
