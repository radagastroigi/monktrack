import os
import tempfile
import unittest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.oauth import build_google_auth_url, generate_pkce_pair


class MonkTrackFullStackE2ETest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(db_path=self.tmp.name)
        self.client = TestClient(self.app)

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.remove(self.tmp.name)

    def test_1_pkce_and_google_auth_url(self):
        verifier, challenge = generate_pkce_pair()
        self.assertNotEqual(verifier, challenge)
        self.assertGreaterEqual(len(verifier), 43)
        url = build_google_auth_url("cid-123", "http://localhost:8000/api/auth/google/callback", "st-xyz", challenge)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("scope=openid+email+profile", url)

    def test_2_goal_counter_and_time_closeness_and_dpdp_erasure(self):
        # 1. Register -> HttpOnly session cookie set automatically
        r = self.client.post("/api/auth/register", json={"email": "builder@example.com", "password": "password123", "name": "Builder"})
        self.assertEqual(r.status_code, 200)

        # 2. Create Goal with 1000-apps Counter + 100-hour (6000m) Time Activity
        g = self.client.post("/api/goals", json={
            "title": "Build 1000 Apps in 1000 Days",
            "why": "Compound product mastery",
            "activities": [
                {"name": "Ship Daily App", "mode": "COUNT", "unit_label": "apps", "daily_target": 1, "total_target": 1000},
                {"name": "Focused Coding", "mode": "TIME", "unit_label": "min", "daily_target": 60, "total_target": 6000},
            ],
        })
        self.assertEqual(g.status_code, 200)
        act_count_id, act_time_id = g.json()["activity_ids"]

        # 3. Log 10 apps across 2 days (1.0% of 1000) and 60 min (1.0% of 6000)
        self.client.post("/api/logs", json={"activity_id": act_count_id, "log_date": "2026-12-09", "value": 5})
        self.client.post("/api/logs", json={"activity_id": act_count_id, "log_date": "2026-12-10", "value": 5})
        self.client.post("/api/logs", json={"activity_id": act_time_id, "log_date": "2026-12-10", "value": 60})

        # 4. Verify Dashboard Closeness & ETA
        dash = self.client.get("/api/dashboard?today=2026-12-10").json()
        self.assertEqual(dash["summary"]["today_time_mins"], 60.0)
        self.assertEqual(dash["summary"]["today_count_total"], 5.0)
        goal = dash["goals"][0]
        self.assertEqual(goal["closeness_pct"], 1.0)
        self.assertIsNotNone(goal["projected_eta"])

        # 5. Export JSON + DPDP Cascade Account Erasure
        exp = self.client.get("/api/privacy/export").json()
        self.assertEqual(len(exp["daily_logs"]), 3)

        erased = self.client.delete("/api/privacy/account")
        self.assertEqual(erased.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
