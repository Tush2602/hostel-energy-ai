import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import allocation
import config


class AllocationTests(unittest.TestCase):
    """Room 101 uses the real trip limits from config.py; rooms 102-104 are dummy rooms."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(allocation, "DB", os.path.join(self.tmp.name, "test.sqlite"))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def limits(self, instant, sustained):
        for name, v in (("TRIP_INSTANT_W", instant), ("TRIP_SUSTAINED_W", sustained)):
            p = patch.object(config, name, v)
            p.start()
            self.patches.append(p)

    # ---------------------------------------------------------- real room 101 follows config.py
    def test_room_101_blocked_when_kettle_exceeds_real_trip_limit(self):
        self.limits(300, 300)                                 # current config.py values
        ok, msg = allocation.request_permission("101")
        self.assertFalse(ok)
        self.assertIn("300 W", msg)
        r101 = allocation.state()["rooms"][0]
        self.assertTrue(r101["limit_is_real"])
        self.assertEqual(r101["limit_w"], 300)
        self.assertFalse(r101["can_request"])
        self.assertEqual(allocation.state()["available_w"], 1200)   # nothing reserved

    def test_room_101_sustained_limit_counts_too(self):
        self.limits(1500, 500)                                # kettle runs > 30 s, so 500 W applies
        self.assertFalse(allocation.request_permission("101")[0])

    def test_room_101_allowed_when_kettle_is_under_real_limit(self):
        self.limits(1500, 1000)                               # README values
        ok, msg = allocation.request_permission("101")
        self.assertTrue(ok)
        self.assertIn("within Room 101", msg)
        r101 = allocation.state()["rooms"][0]
        self.assertEqual(r101["limit_w"], 1000)               # the real limit is not raised
        self.assertTrue(r101["active"])

    # ---------------------------------------------------------- dummy rooms / simulated capacity
    def test_capacity_duplicate_cancel(self):
        self.limits(1500, 1000)
        self.assertTrue(allocation.request_permission("101")[0])
        self.assertFalse(allocation.request_permission("101")[0])
        self.assertTrue(allocation.request_permission("102")[0])
        self.assertEqual(allocation.state()["available_w"], 0)
        self.assertFalse(allocation.request_permission("103")[0])
        self.assertTrue(allocation.cancel("101")[0])
        self.assertTrue(allocation.request_permission("103")[0])
        self.assertFalse(allocation.request_permission("999")[0])

    def test_dummy_room_limits_are_marked_simulated(self):
        self.limits(300, 300)
        self.assertTrue(allocation.request_permission("102")[0])
        r102 = allocation.state()["rooms"][1]
        self.assertFalse(r102["limit_is_real"])
        self.assertEqual(r102["limit_w"], allocation.TEMP_LIMIT_W)

    def test_expiry_releases_capacity(self):
        with patch("allocation.time.time", return_value=1000):
            self.assertTrue(allocation.request_permission("102")[0])
        with patch("allocation.time.time", return_value=1120):
            s = allocation.state()
            self.assertFalse(s["rooms"][1]["active"])
            self.assertEqual(s["available_w"], 1200)
            self.assertFalse(allocation.cancel("102")[0])     # expired -> nothing to cancel
            self.assertTrue(allocation.request_permission("102")[0])

    def test_concurrent_capacity(self):
        self.limits(1500, 1000)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(allocation.request_permission, allocation.ROOMS))
        self.assertEqual(sum(ok for ok, _ in results), 2)
        self.assertEqual(allocation.state()["available_w"], 0)


if __name__ == "__main__":
    unittest.main()
