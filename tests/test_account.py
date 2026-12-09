"""Full ASGI application against a private database, with zero OpenAI traffic."""

import os
import secrets
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from server import core
from server.main import app


class AccountIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(
            os.environ,
            {
                "DATABASE_PATH": str(Path(self.temp.name) / "records.db"),
                "APP_PASSWORD": "quartz-tests-2026",
                "OPENAI_API_KEY": "",
                "COOKIE_SECURE": "true",
                "PUBLIC_ORIGIN": "https://coach.test",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = TestClient(app, base_url="https://coach.test")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def login(self):
        r = self.client.post("/api/login", json={"password": "quartz-tests-2026"})
        self.assertEqual(r.status_code, 200)
        cookie = r.headers["set-cookie"].lower()
        for prop in ("httponly", "secure", "samesite=strict"):
            self.assertIn(prop, cookie)

    def test_account_security_profile_version_and_full_delete(self):
        c = self.client
        self.assertEqual(c.get("/api/export").status_code, 401)
        self.assertFalse(c.get("/api/me").json()["configured"])
        self.assertNotIn("settings", c.get("/api/me?preferences=true").json())
        self.login()
        self.assertEqual(
            c.patch(
                "/api/settings",
                headers={"Origin": "https://another.test"},
                json={"budget_usd": 1},
            ).status_code,
            403,
        )
        self.assertEqual(
            c.patch("/api/settings", json={"timezone": "missing/timezone"}).status_code,
            422,
        )
        self.assertEqual(
            c.patch(
                "/api/settings",
                json={"timezone": "Asia/Hong_Kong", "budget_usd": 0, "cycle_day": 20},
            ).json()["budget_usd"],
            0,
        )
        f = c.put(
            "/api/facts",
            json={
                "facts": [
                    {
                        "text": "Pilot estimate is provisional.",
                        "status": "preliminary",
                        "source": "my lab notes",
                        "allowed": True,
                    }
                ]
            },
        ).json()[0]
        self.assertTrue(f["confirmed"])
        f.update(text="Pilot result under review.")
        result = c.put("/api/facts", json={"facts": [f]})
        self.assertEqual(result.json()[0]["version"], 2)
        self.assertEqual(c.put("/api/facts", json={"facts": [f]}).status_code, 409)
        exported = c.get("/api/export")
        self.assertEqual(exported.headers["cache-control"], "no-store")
        self.assertNotIn("token_hash", exported.text)
        self.assertNotIn("quartz-tests", exported.text)
        self.assertIn("Pilot estimate is provisional.", exported.text)
        self.assertIn("Pilot result under review.", exported.text)
        self.assertEqual(
            c.request("DELETE", "/api/records", json={"confirm": "no"}).status_code, 422
        )
        self.assertEqual(
            c.request("DELETE", "/api/records", json={"confirm": "DELETE"}).status_code,
            200,
        )
        self.assertEqual(c.get("/api/facts").json(), [])
        self.assertEqual(c.get("/api/export").json()["data"]["profile_facts"], [])
        self.assertGreaterEqual(len(c.get("/api/scenarios").json()), 80)
        self.assertEqual(c.post("/api/logout").status_code, 200)
        self.assertEqual(c.get("/api/export").status_code, 401)

    def test_private_project_key_is_write_only_and_survives_reopening(self):
        client = self.client
        path = "/api/openai-key"
        origin = {"Origin": "https://coach.test"}
        key = "sk-proj-" + secrets.token_hex(20)
        body = {"key": key}
        self.assertEqual(client.put(path, headers=origin, json=body).status_code, 401)
        self.assertEqual(client.get(path).status_code, 401)
        self.login()
        self.assertEqual(
            client.put(
                path, headers={"Origin": "https://elsewhere.test"}, json=body
            ).status_code,
            403,
        )
        self.assertEqual(client.put(path, json=body).status_code, 403)
        invalid = client.put(path, headers=origin, json={"key": key + " invalid"})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(key, invalid.text)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "environment-fixture"}):
            saved = client.put(path, headers=origin, json=body)
            self.assertEqual(saved.json(), {"configured": True, "source": "saved"})
            self.assertEqual(core.openai_key(), key)
            self.assertEqual(stat.S_IMODE(core._key_file().stat().st_mode), 0o600)
            self.assertEqual(
                stat.S_IMODE(core._key_file().parent.stat().st_mode), 0o700
            )
            # A separate interpreter reads the saved credential without echoing it.
            opened = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from server.core import openai_key; import sys; sys.exit(openai_key()!=sys.stdin.read())",
                ],
                input=key,
                text=True,
                cwd=core.ROOT,
            )
            self.assertEqual(opened.returncode, 0)
            for url in (path, "/api/me", "/api/export", "/api/settings", "/api/usage"):
                response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(key, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn(key.encode(), core.db_path().read_bytes())
            self.assertEqual(
                client.delete(path, headers=origin).json(),
                {"configured": True, "source": "environment"},
            )
            self.assertEqual(core.openai_key(), "environment-fixture")
        self.assertEqual(
            client.get(path).json(), {"configured": False, "source": "none"}
        )

    def test_key_rotation_waits_for_reserved_live_or_text_work(self):
        from server import live

        self.login()
        path, headers = "/api/openai-key", {"Origin": "https://coach.test"}
        original = "sk-proj-" + secrets.token_hex(20)
        self.assertEqual(
            self.client.put(path, headers=headers, json={"key": original}).status_code,
            200,
        )
        with core.db() as conn:
            conn.execute(
                "INSERT INTO learning_jobs VALUES(?,?,?)", ("test", "owner", None)
            )
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 409)
        with core.db() as conn:
            conn.execute("DELETE FROM learning_jobs")
        attempt = self.client.post(
            "/api/attempts",
            json={"scenario_id": "seed-ielts-map-guided", "style": "guided"},
        ).json()
        live._reserve_live("owner", attempt["id"])
        changed = self.client.put(
            path, headers=headers, json={"key": "sk-proj-" + secrets.token_hex(20)}
        )
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(core.openai_key(), original)
        with core.db() as conn:
            conn.execute(
                "UPDATE live_sessions SET status='rejected' WHERE attempt_id=?",
                (attempt["id"],),
            )

    def test_live_provider_auth_and_expired_app_session(self):
        from server import live

        self.login()
        c = self.client
        aid = c.post("/api/attempts", json={
            "scenario_id": "seed-ielts-map-guided", "style": "guided",
        }).json()["id"]
        body = {"attempt_id": aid, "offer": "v=0\r\n"}
        error = live.provider._api_error(401, creating=True)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-placeholder"}), patch.object(
            live.provider, "create", side_effect=error
        ) as create:
            rejected = c.post("/api/live", json=body)
            self.assertEqual(rejected.status_code, 424)
            self.assertIn("HTTP 401", rejected.json()["detail"])
            self.assertTrue(c.get("/api/me").json()["authenticated"])
            self.assertIsNone(live._lease("owner"))
            self.assertEqual(live.usage_summary("owner")["estimated_usd"], 0)
            with patch.object(live.provider, "create", return_value=("fixture-session", "answer")), patch.object(
                live.provider, "attach", side_effect=live.provider._api_error(401, creating=False)
            ):
                unconfirmed = c.post("/api/live", json=body)
                self.assertEqual(unconfirmed.status_code, 502)
                self.assertEqual(live._lease("owner")["status"], "unconfirmed")
            with core.db() as conn:
                conn.execute("UPDATE sessions SET expires=0")
            expired = c.post("/api/live", json=body)
            self.assertEqual(expired.status_code, 401)
            self.assertFalse(c.get("/api/me").json()["authenticated"])
            create.assert_awaited_once()

    def test_daily_reuse_and_independent_attempts_through_http(self):
        self.login()
        c = self.client
        plan = c.get("/api/daily", params={"mode": "ielts", "style": "mock"}).json()
        sid = plan["scenario"]["id"]
        self.assertEqual(
            c.get("/api/daily?mode=ielts&style=mock").json()["scenario"]["id"], sid
        )
        self.assertEqual(plan["scenario"]["sourceType"], "curated_practice")
        body = {"scenario_id": sid, "style": "mock"}
        a, b = [c.post("/api/attempts", json=body).json()["id"] for _ in range(2)]
        self.assertNotEqual(a, b)
        r = c.post("/api/live", json={"attempt_id": a, "offer": "v=0\r\n"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("OPENAI_API_KEY", r.json()["detail"])
        self.assertIsNone(c.get("/api/live/status").json()["session"])
        self.assertEqual(c.get("/api/usage").json()["estimated_usd"], 0)
        self.assertEqual(c.delete("/api/attempts/" + a).status_code, 200)
        self.assertEqual(c.get("/api/attempts/" + a).status_code, 404)
        self.assertEqual(c.get("/api/attempts/" + b).json()["scenario_id"], sid)
        self.assertNotIn(a, c.get("/api/export").text)
        # Reopen a second SQLite connection after request finalization.
        with core.db() as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM question_attempts").fetchone()[0], 1
            )

    def test_catalog_groups_equal_copies_and_preserves_attempts_and_other_bookmarks(
        self,
    ):
        from server import learning

        self.login()
        c = self.client
        seed = "seed-ielts-book-guided"
        original = learning.get_scenario("owner", seed)
        original.pop("favorite")
        copy = original | {
            "id": "same-book",
            "stagePlan": learning.stage_plan("ielts", "guided", 5),
        }
        variant = original | {
            "id": "different-book",
            "openerEn": "Which book changed your view?",
        }
        with core.db() as conn:
            for item in (copy, variant):
                learning.insert_scenario(conn, "owner", item)
        for sid in (seed, copy["id"], variant["id"]):
            self.assertEqual(
                c.post(
                    f"/api/scenarios/{sid}/favorite", json={"favorite": True}
                ).status_code,
                200,
            )
        attempt = c.post(
            "/api/attempts", json={"scenario_id": seed, "style": "guided"}
        ).json()
        catalog = c.get("/api/scenarios?mode=ielts&style=guided&catalog=true").json()
        saved = [s for s in catalog if s["favorite"]]
        self.assertEqual(len(saved), 2)
        same = next(s for s in saved if s["openerEn"] == original["openerEn"])
        c.post(
            "/api/scenarios/" + same["id"] + "/favorite?catalog=true",
            json={"favorite": False},
        ).raise_for_status()
        saved = [s["id"] for s in c.get("/api/scenarios").json() if s["favorite"]]
        self.assertEqual(saved, [variant["id"]])
        self.assertEqual(
            c.get("/api/attempts/" + attempt["id"]).json()["scenario_id"], seed
        )

    def test_creation_throttle_preserves_cached_reads_and_close(self):
        from server.main import _creation_windows

        _creation_windows.clear()
        self.addCleanup(_creation_windows.clear)
        self.login()
        c = self.client
        for _ in range(15):
            self.assertEqual(c.post("/api/daily/refresh").status_code, 200)
        self.assertEqual(c.post("/api/daily/refresh").status_code, 429)
        self.assertEqual(c.get("/api/daily").status_code, 200)
        self.assertEqual(
            c.post("/api/live/missing/close", json={"reason": "pause"}).status_code, 404
        )

    def test_login_limit_and_private_responses(self):
        for _ in range(12):
            response = self.client.post("/api/login", json={"password": "incorrect"})
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("incorrect", response.text)
        self.assertEqual(
            self.client.post("/api/login", json={"password": "incorrect"}).status_code,
            429,
        )
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-secret-not-a-credential"}):
            for path in ("/", "/api/me", "/app.js", "/sw.js", "/.env"):
                self.assertNotIn(
                    "test-secret-not-a-credential", self.client.get(path).text
                )


if __name__ == "__main__":
    unittest.main()
