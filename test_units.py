"""유닛 테스트 — 기간 파서·날짜 필터·D-day·24KB 가드·tool 메타·0건 문구 (네트워크 없음).

실행: PYTHONIOENCODING=utf-8 python -m unittest test_units -v
"""

from __future__ import annotations

import asyncio
import unittest
from datetime import date, timedelta

import cards
import data
import server


class TestPeriodParser(unittest.TestCase):
    def test_dot_format(self):
        self.assertEqual(
            data.parse_period("2026.06.30~2026.07.01"), (date(2026, 6, 30), date(2026, 7, 1))
        )

    def test_slash_with_spaces(self):

        self.assertEqual(
            data.parse_period("2026/07/01 ~ 2026/07/02"), (date(2026, 7, 1), date(2026, 7, 2))
        )

    def test_compact_format(self):
        self.assertEqual(data.parse_period("20260630~20260701"), (date(2026, 6, 30), date(2026, 7, 1)))

    def test_single_date(self):
        self.assertEqual(data.parse_period("2026/07/03"), (date(2026, 7, 3), date(2026, 7, 3)))

    def test_unicode_tilde_separators(self):

        self.assertEqual(
            data.parse_period("2026.06.30∼2026.07.01"), (date(2026, 6, 30), date(2026, 7, 1))
        )
        self.assertEqual(
            data.parse_period("2026/06/30 ～ 2026/07/01"), (date(2026, 6, 30), date(2026, 7, 1))
        )

    def test_garbage_returns_none(self):
        self.assertIsNone(data.parse_period("미정"))
        self.assertIsNone(data.parse_period(""))
        self.assertIsNone(data.parse_period(None))
        self.assertIsNone(data.parse_period("2026/13/40 ~ 2026/14/50"))


def rec(name, code, start, end):
    return {"name": name, "code": code, "subscr_start": start, "subscr_end": end}


class TestFilters(unittest.TestCase):
    today = date(2026, 7, 7)

    recs = [
        rec("지난종목", "000001", date(2026, 7, 1), date(2026, 7, 2)),
        rec("진행중", "000002", date(2026, 7, 6), date(2026, 7, 8)),
        rec("이번주말", "000003", date(2026, 7, 10), date(2026, 7, 12)),
        rec("다음주", "000004", date(2026, 7, 14), date(2026, 7, 15)),
        rec("먼미래", "000005", date(2026, 8, 20), date(2026, 8, 21)),
        rec("파싱실패", "000006", None, None),
    ]

    def test_week_range(self):
        self.assertEqual(data.week_range(self.today), (date(2026, 7, 6), date(2026, 7, 12)))

    def test_filter_week(self):
        names = [r["name"] for r in data.filter_week(self.recs, self.today)]
        self.assertEqual(names, ["진행중", "이번주말"])

    def test_filter_upcoming_14d(self):
        names = [r["name"] for r in data.filter_upcoming(self.recs, self.today, 14)]
        self.assertEqual(names, ["진행중", "이번주말", "다음주"])

    def test_filter_upcoming_includes_ongoing(self):

        names = [r["name"] for r in data.filter_upcoming(self.recs, date(2026, 7, 8), 1)]
        self.assertIn("진행중", names)

    def test_next_upcoming(self):
        nxt = data.next_upcoming(self.recs, self.today)
        self.assertEqual(nxt["name"], "이번주말")

    def test_find_record_code_exact_and_name_partial(self):
        best, _ = data.find_record(self.recs, "000004")
        self.assertEqual(best["name"], "다음주")
        best, _ = data.find_record(self.recs, "이번주")
        self.assertEqual(best["name"], "이번주말")
        best, rest = data.find_record(self.recs, "없는종목")
        self.assertIsNone(best)

    def test_find_record_fallback_prefers_parsed_dates(self):

        recs = [
            rec("옛날종목", "100001", date(2020, 1, 1), date(2020, 1, 2)),
            rec("옛날종목투", "100002", None, None),
        ]
        best, _ = data.find_record(recs, "옛날")
        self.assertEqual(best["name"], "옛날종목")


class TestDday(unittest.TestCase):
    today = date(2026, 7, 7)

    def test_before_start(self):
        self.assertEqual(
            cards.dday_label(date(2026, 7, 10), date(2026, 7, 11), self.today), "청약 시작 D-3"
        )

    def test_ongoing(self):
        self.assertEqual(
            cards.dday_label(date(2026, 7, 6), date(2026, 7, 8), self.today), "청약 진행 중 (마감 D-1)"
        )

    def test_closes_today(self):
        self.assertEqual(cards.dday_label(date(2026, 7, 6), date(2026, 7, 7), self.today), "오늘 마감")

    def test_closed(self):
        self.assertEqual(cards.dday_label(date(2026, 7, 1), date(2026, 7, 2), self.today), "청약 마감")


class TestGuard24KB(unittest.TestCase):
    def test_normal_under_cap(self):
        text = cards.guard_24kb("헤더", ["카드1", "카드2"], "푸터")
        self.assertLess(len(text.encode("utf-8")), cards.HARD_CAP)
        self.assertIn("카드2", text)

    def test_oversized_cards_are_dropped(self):
        big = "가" * 8000
        text = cards.guard_24kb("헤더", [big, big, big], "푸터")
        self.assertLess(len(text.encode("utf-8")), cards.HARD_CAP)
        self.assertIn("생략", text)

    def test_oversized_header_truncated(self):
        text = cards.guard_24kb("나" * 20000, [], "푸터")
        self.assertLess(len(text.encode("utf-8")), cards.HARD_CAP)


class TestFmtNum(unittest.TestCase):
    def test_left_padded_digits(self):
        self.assertEqual(data.fmt_num("   112000000", "주"), "112,000,000주")

    def test_non_numeric_passthrough(self):
        self.assertEqual(data.fmt_num("  미정 "), "미정")


class TestNormalize(unittest.TestCase):
    def test_assign_qty_zero_or_empty_is_undecided(self):

        self.assertEqual(data.normalize({"assign_stk_qty": "0"})["assign_stk_qty"], "미정")
        self.assertEqual(data.normalize({})["assign_stk_qty"], "미정")
        self.assertEqual(data.normalize({"assign_stk_qty": " 1500000"})["assign_stk_qty"], "1,500,000주")

    def test_capital_fields_excluded(self):

        r = data.normalize({"pub_bf_cap": "3194896", "pub_af_cap": "150000"})
        self.assertNotIn("pub_bf_cap", r)
        self.assertNotIn("pub_af_cap", r)


class TestToolMeta(unittest.TestCase):
    """PlayMCP 공식 요건 — annotations 5종 전부 값 지정, description ≤1,024자 + 서비스명 병기."""

    @classmethod
    def setUpClass(cls):
        cls.tools = asyncio.run(server.mcp.list_tools())

    def test_five_tools_registered(self):
        self.assertEqual(
            sorted(t.name for t in self.tools),
            ["forfeit_schedule", "ipo_detail", "save_to_calendar", "this_week_ipos", "upcoming_ipos"],
        )

    def test_annotations_all_five_set(self):
        for t in self.tools:
            ann = t.annotations
            self.assertIsNotNone(ann, t.name)
            self.assertTrue(ann.title, t.name)
            self.assertIs(ann.readOnlyHint, True, t.name)
            self.assertIs(ann.destructiveHint, False, t.name)
            self.assertIs(ann.openWorldHint, False, t.name)
            self.assertIs(ann.idempotentHint, True, t.name)

    def test_description_length_and_service_name(self):
        for t in self.tools:
            self.assertLessEqual(len(t.description or ""), 1024, t.name)
            self.assertIn("따상 - 공모주 일정", t.description, t.name)

    def test_server_name_bilingual(self):
        self.assertIn("공모주 캘린더(IPO Calendar)", server.mcp.name)
        self.assertIn("공모주 캘린더(IPO Calendar)", server.mcp.instructions or "")


class TestZeroResultMessages(unittest.TestCase):
    """0건 응답 — KSD 등록 지연 안내 + 90일 전체 0건일 때 기간 확대 권유 제거."""

    def setUp(self):
        self._ipos, self._forfeits = data.CACHE.ipos, data.CACHE.forfeits
        self._updated = data.CACHE.updated_at
        self._ensure = data.Cache.ensure_fresh_async
        data.Cache.ensure_fresh_async = lambda self: None
        data.CACHE.updated_at = data.now_kst()  # ready=True

    def tearDown(self):
        data.CACHE.ipos, data.CACHE.forfeits = self._ipos, self._forfeits
        data.CACHE.updated_at = self._updated
        data.Cache.ensure_fresh_async = self._ensure

    def test_upcoming_zero_has_ksd_note(self):
        data.CACHE.ipos = []
        text = server.upcoming_ipos(days=14)
        self.assertIn(server.KSD_NOTE, text)
        self.assertIn("현재 조회 범위(향후 90일) 전체에도", text)

    def test_this_week_zero_total_no_expand_suggestion(self):
        data.CACHE.ipos = []
        text = server.this_week_ipos()
        self.assertIn(server.KSD_NOTE, text)
        self.assertIn("현재 조회 범위(향후 90일) 전체에도", text)
        self.assertNotIn("더 넓게 볼 수 있어요", text)

    def test_this_week_zero_but_future_exists_keeps_expand_suggestion(self):
        today = data.today_kst()
        data.CACHE.ipos = [
            rec("먼종목", "999999", today + timedelta(days=40), today + timedelta(days=41))
        ]
        text = server.this_week_ipos()
        self.assertIn(server.KSD_NOTE, text)
        self.assertIn("가장 가까운 청약", text)
        self.assertIn("더 넓게 볼 수 있어요", text)


def full_rec(name, code, start, end):
    """카드 렌더링에 필요한 필드까지 채운 레코드 (server 레벨 호출용)."""
    return {
        **rec(name, code, start, end),
        "price": "12,000원",
        "lead_mgr": "한국투자증권",
        "list_label": "미정",
        "face_value": "500원",
        "assign_stk_qty": "1,500,000주",
    }


class TestLenientInputs(unittest.TestCase):
    """관용 입력 — 종목코드 숫자(int) 수용, this_week_ipos 잉여 days 무시."""

    def setUp(self):
        self._ipos, self._forfeits = data.CACHE.ipos, data.CACHE.forfeits
        self._updated = data.CACHE.updated_at
        self._ensure = data.Cache.ensure_fresh_async
        data.Cache.ensure_fresh_async = lambda self: None
        data.CACHE.updated_at = data.now_kst()  # ready=True

    def tearDown(self):
        data.CACHE.ipos, data.CACHE.forfeits = self._ipos, self._forfeits
        data.CACHE.updated_at = self._updated
        data.Cache.ensure_fresh_async = self._ensure

    def test_ipo_detail_accepts_int_code(self):
        today = data.today_kst()
        data.CACHE.ipos = [
            full_rec("레메디", "387690", today + timedelta(days=3), today + timedelta(days=4))
        ]
        text = server.ipo_detail(387690)
        self.assertIn("레메디 (387690) 공모주 상세 정보예요", text)

    def test_save_to_calendar_accepts_int_code(self):
        today = data.today_kst()
        data.CACHE.ipos = [
            full_rec("레메디", "387690", today - timedelta(days=10), today - timedelta(days=9))
        ]
        text = server.save_to_calendar(387690)
        self.assertIn("이미 지나서 일정을 만들지 않았어요", text)

    def test_this_week_ipos_ignores_extra_days(self):
        today = data.today_kst()
        data.CACHE.ipos = [full_rec("진행중", "000002", today, today + timedelta(days=1))]
        text = server.this_week_ipos(days=7)
        self.assertIn("이번 주", text)
        self.assertIn("진행중 (000002)", text)

        self.assertEqual(text, server.this_week_ipos())


class TestRefreshResilience(unittest.TestCase):
    """KIS(확정)·DART(예정) 두 소스 독립 — 한쪽 실패해도 다른 쪽으로 응답, 둘 다 실패만 실패."""

    def setUp(self):
        import forward

        self._fetch, self._fwd = data._fetch, forward.fetch_upcoming
        self._state = (
            data.CACHE.ipos,
            data.CACHE.forfeits,
            data.CACHE.updated_at,
            data.CACHE.last_error,
        )
        data.CACHE.ipos, data.CACHE.forfeits, data.CACHE.updated_at, data.CACHE.last_error = (
            [],
            [],
            None,
            None,
        )

    def tearDown(self):
        import forward

        data._fetch, forward.fetch_upcoming = self._fetch, self._fwd
        data.CACHE.ipos, data.CACHE.forfeits, data.CACHE.updated_at, data.CACHE.last_error = self._state

    def _set(self, kis_ok, fwd_ok):
        import forward

        if kis_ok:
            data._fetch = lambda tr, path: (
                [{"isin_name": "레메디", "sht_cd": "387690", "subscr_dt": "2026/07/01 ~ 2026/07/02"}]
                if "pub" in path
                else []
            )
        else:

            def boom(tr, path):
                raise RuntimeError("KIS 500")

            data._fetch = boom
        forward.fetch_upcoming = (
            (lambda today: [{"name": "예정종목", "code": "", "subscr_end": date(2099, 1, 1)}])
            if fwd_ok
            else (lambda today: (_ for _ in ()).throw(RuntimeError("DART down")))
        )

    def test_kis_fail_forward_survives(self):

        self._set(kis_ok=False, fwd_ok=True)
        self.assertTrue(data.CACHE.refresh())
        self.assertEqual([r["name"] for r in data.CACHE.ipos], ["예정종목"])

    def test_forward_fail_kis_survives(self):
        self._set(kis_ok=True, fwd_ok=False)
        self.assertTrue(data.CACHE.refresh())
        self.assertEqual([r["name"] for r in data.CACHE.ipos], ["레메디"])

    def test_both_fail_keeps_old_cache(self):
        self._set(kis_ok=False, fwd_ok=False)
        self.assertFalse(data.CACHE.refresh())
        self.assertFalse(data.CACHE.ready)


if __name__ == "__main__":
    unittest.main(verbosity=2)
