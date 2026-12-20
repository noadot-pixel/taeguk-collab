"""봇의 순수 로직 시험: 링크 해석, 토큰 라벨, 저장소 규칙. 네트워크·디스코드 없이 돈다.

    cd bot && python -m unittest discover -s tests
"""
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import wplace  # noqa: E402
from caelestis_api import MAX_LABEL_LENGTH, bound_label  # noqa: E402
from store import Conflict, Store  # noqa: E402


def link_for(global_x: int, global_y: int) -> str:
    """wplace가 공유하는 방식처럼 픽셀 정중앙의 lat/lng로 링크를 만든다."""
    size = wplace.WPLACE_MAP_SIZE
    lng = (global_x + 0.5) / size * 360.0 - 180.0
    y_norm = 1.0 - 2.0 * (global_y + 0.5) / size
    lat = math.degrees(2 * math.atan(math.exp(y_norm * math.pi)) - math.pi / 2)
    return f"https://wplace.live/?lat={lat}&lng={lng}&zoom=20"


class LinkTests(unittest.TestCase):
    def test_round_trip_lands_on_the_same_pixel(self):
        for gx, gy in [(1774040, 795100), (0, 0), (1, 1), (999, 1000), (2047999, 2047999), (1234567, 765432)]:
            coords = wplace.parse_link(link_for(gx, gy))
            self.assertIsNotNone(coords)
            self.assertEqual(coords.global_xy, (gx, gy))

    def test_rejects_other_hosts_and_garbage(self):
        self.assertIsNone(wplace.parse_link("https://evil-wplace.live.example.com/?lat=1&lng=1"))
        self.assertIsNone(wplace.parse_link("https://wplace.live/?lat=abc&lng=1"))
        self.assertIsNone(wplace.parse_link("https://wplace.live/"))
        self.assertIsNone(wplace.parse_link("https://wplace.live/?lat=95&lng=1"))
        self.assertIsNone(wplace.parse_link("https://wplace.live/?lat=1&lng=1&" + "x" * 600))
        self.assertIsNotNone(wplace.parse_link("https://www.wplace.live/?lat=37.5&lng=127.0"))

    def test_coords_text_round_trip(self):
        c = wplace.PixelCoords(1774, 795, 40, 100)
        self.assertEqual(wplace.PixelCoords.from_text(c.as_text()), c)


class LabelTests(unittest.TestCase):
    def test_label_ends_with_binding_tag_and_fits(self):
        label = bound_label("홍길동", 12345)
        self.assertEqual(label, "홍길동#12345 [wplace:12345]")
        long = bound_label("x" * 500, 987654321)
        self.assertLessEqual(len(long), MAX_LABEL_LENGTH)
        self.assertTrue(long.endswith("[wplace:987654321]"))
        self.assertTrue(bound_label("   ", 7).startswith("member#7"))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "bot.sqlite"))

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def test_first_approved_account_is_active_and_later_ones_are_reported(self):
        s = self.store
        s.request_account("1", 100, "main", None)
        self.assertEqual(s.approve(100, "admin").status, "active")
        s.request_account("1", 200, "alt", None)
        self.assertEqual(s.approve(200, "admin").status, "reported")
        self.assertEqual(s.active_account("1").wplace_id, 100)

    def test_a_number_cannot_move_to_another_person(self):
        s = self.store
        s.request_account("1", 100, "main", None)
        with self.assertRaises(Conflict):
            s.request_account("2", 100, "main", None)

    def test_switch_active_keeps_one_active(self):
        s = self.store
        for wid in (100, 200):
            s.request_account("1", wid, f"n{wid}", None)
            s.approve(wid, "admin")
        s.set_active("1", 200, "admin")
        statuses = {a.wplace_id: a.status for a in s.accounts_of("1")}
        self.assertEqual(statuses, {100: "reported", 200: "active"})

    def test_reject_only_removes_pending(self):
        s = self.store
        s.request_account("1", 100, "main", None)
        s.approve(100, "admin")
        self.assertIsNone(s.reject(100))
        self.assertIsNotNone(s.account(100))

    def test_approving_twice_fails(self):
        s = self.store
        s.request_account("1", 100, "main", None)
        s.approve(100, "admin")
        with self.assertRaises(LookupError):
            s.approve(100, "admin")

    def test_tokens_and_bans(self):
        s = self.store
        s.add_token("h1", 100, "1", "report")
        s.add_token("h2", 100, "1", "admin")
        self.assertEqual({t.token_hash for t in s.live_tokens("1")}, {"h1", "h2"})
        s.mark_revoked("h1")
        self.assertEqual([t.token_hash for t in s.live_tokens("1")], ["h2"])
        s.ban("1", "griefing", "admin")
        self.assertEqual(s.ban_of("1")["reason"], "griefing")
        self.assertTrue(s.unban("1"))
        self.assertIsNone(s.ban_of("1"))

    def test_import_skips_conflicts(self):
        s = self.store
        self.assertTrue(s.import_active("1", 100, "main", "1,2,3,4", "mirbot"))
        self.assertFalse(s.import_active("2", 100, "other", None, "mirbot"))
        self.assertFalse(s.import_active("1", 300, "second", None, "mirbot"))


if __name__ == "__main__":
    unittest.main()
