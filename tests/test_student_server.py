import os
import tempfile
import unittest
from unittest.mock import patch

import allocation
import config
from student_server import create_student_app


class FakeMonitor:
    def get_state(self):
        return {"ready": True, "online": False, "last_time": "yesterday", "secret": "not returned",
                "billing": {"today": {"kwh": 0.4}, "month": {"kwh": 2.5, "bill": None},
                            "forecast": {"kwh": 9.0}, "computed_at": "now",
                            "settings": {"allowance_kwh": 30.0, "rate_per_kwh": 7.0, "configured": True,
                                         "message": None, "editable": True,
                                         "edit_note": "Changes need the manager PIN."}}}


class StudentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(allocation, "DB", os.path.join(self.tmp.name, "test.db")),
                        patch.object(config, "TRIP_INSTANT_W", 1500),
                        patch.object(config, "TRIP_SUSTAINED_W", 1000)]
        for p in self.patches:
            p.start()
        self.c = create_student_app(FakeMonitor()).test_client()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_billing_is_limited_to_what_students_need(self):
        data = self.c.get("/api/student").get_json()
        self.assertEqual(data["billing"]["month"]["kwh"], 2.5)
        self.assertNotIn("secret", data)
        self.assertNotIn("edit_note", data["billing"]["settings"])      # manager-only details stay out
        self.assertNotIn("editable", data["billing"]["settings"])
        self.assertEqual(data["billing"]["settings"]["allowance_kwh"], 30.0)
        self.assertEqual(self.c.get("/api/billing/settings").status_code, 404)
        self.assertEqual(self.c.post("/api/billing/settings", json={}).status_code, 404)

    def test_no_monitor(self):
        self.assertFalse(create_student_app().test_client().get("/api/student").get_json()["ready"])

    def test_routes(self):
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertEqual(self.c.post("/api/allocation/101/request").status_code, 200)
        self.assertEqual(self.c.post("/api/allocation/102/request").status_code, 200)
        self.assertEqual(self.c.post("/api/allocation/103/request").status_code, 409)
        self.assertEqual(self.c.post("/api/allocation/101/cancel").status_code, 200)
        self.assertEqual(self.c.post("/api/allocation/103/request").status_code, 200)
        self.assertEqual(self.c.post("/api/allocation/104/request",
                                     headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.c.post("/api/allocation/101/explode").status_code, 404)

    def test_room_101_refused_with_low_real_limit(self):
        with patch.object(config, "TRIP_INSTANT_W", 300), patch.object(config, "TRIP_SUSTAINED_W", 300):
            r = self.c.post("/api/allocation/101/request")
            self.assertEqual(r.status_code, 409)
            self.assertIn("trip limit", r.get_json()["message"])


if __name__ == "__main__":
    unittest.main()
