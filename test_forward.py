"""forward.py (DART 예정 청약) 단위 테스트 — 실 네트워크 없이 파서·팩토리 검증."""

import unittest
from datetime import date

import forward


class TestBuildRecord(unittest.TestCase):
    def test_band_and_defaults(self):
        r = forward.build_record(
            name="알파바이오",
            start=date(2026, 7, 13),
            end=date(2026, 7, 14),
            source="dart",
            band=(18500, 21500),
            pay=date(2026, 7, 16),
            refund=date(2026, 7, 16),
            lead="KB증권",
            shares=2565000,
        )
        self.assertEqual(r["name"], "알파바이오")
        self.assertEqual(r["price_band"], "18,500~21,500원")
        self.assertEqual(r["price"], "미정")
        self.assertEqual(r["subscr_raw"], "2026.07.13 ~ 2026.07.14")
        self.assertEqual(r["refund_raw"], "2026.07.16")
        self.assertEqual(r["lead_mgr"], "KB증권")
        self.assertEqual(r["assign_stk_qty"], "2,565,000주")
        self.assertEqual(r["list_label"], "상장일 미정")
        self.assertEqual(r["source"], "dart")
        self.assertEqual(r["code"], "")

    def test_no_band_no_lead(self):
        r = forward.build_record(name="X", start=date(2026, 7, 1), end=date(2026, 7, 2), source="dart")
        self.assertIsNone(r["price_band"])
        self.assertEqual(r["lead_mgr"], "-")
        self.assertEqual(r["assign_stk_qty"], "미정")


DOC_DOT = (
    "모집 또는 매출에 관한 일반사항 "
    "청약기일 납입기일 청약공고일 배정공고일 배정기준일 "
    "2026.07.13 ~ 2026.07.14 2026.07.16 2026.07.10 2026.07.09 2026.07.08 "
    "희망공모가액은 18,500 원 ~ 21,500원 으로 결정 "
    "대표주관회사인 KB증권㈜ 및 공동주관회사인 IBK투자증권㈜ "
    "증권의종류 증권수량 액면가액 모집(매출)가액 모집(매출)총액 모집(매출)방법 "
    "보통주 2,565,000 500 18,500 47,452,500,000 일반공모"
)

DOC_YMD = (
    "청약기일 납입기일 청약공고일 배정공고일 배정기준일 "
    "2026년 08월 06일 ~ 2026년 08월 07일 2026년 08월 11일 2026년 08월 05일 2026년 08월 04일 "
    "공모가액 23,000원 ~ 28,000원 "
    "대표주관회사 디비증권 "
    "모집(매출)방법 보통주 1,000,000 500 23,000 23,000,000,000 일반공모"
)


DOC_AMEND = (
    "정정 전 청약기일 납입기일 청약공고일 배정공고일 배정기준일 "
    "2026년 06월 18일 ~ 2026년 06월 19일 2026년 06월 23일 2026년 06월 18일 2026년 06월 17일 "
    "정정 후 청약기일 납입기일 청약공고일 배정공고일 배정기준일 "
    "2026년 08월 05일 ~ 2026년 08월 06일 2026년 08월 10일 2026년 08월 05일 2026년 08월 04일 "
    "공모가액 22,000원 ~ 27,000원 대표주관회사 유진투자증권 "
    "모집(매출)방법 보통주 2,000,000 500 22,000 44,000,000,000 일반공모"
)


class TestParseDoc(unittest.TestCase):
    T = date(2026, 7, 8)

    def test_dot_format(self):
        d = forward.parse_doc(DOC_DOT, self.T)
        self.assertEqual(d["subscr"], (date(2026, 7, 13), date(2026, 7, 14)))
        self.assertEqual(d["pay"], date(2026, 7, 16))
        self.assertEqual(d["band"], ("18,500", "21,500"))
        self.assertEqual(d["lead"], "KB증권")
        self.assertEqual(d["shares"], "2,565,000")

    def test_ymd_format(self):
        d = forward.parse_doc(DOC_YMD, self.T)
        self.assertEqual(d["subscr"], (date(2026, 8, 6), date(2026, 8, 7)))
        self.assertEqual(d["pay"], date(2026, 8, 11))
        self.assertEqual(d["band"], ("23,000", "28,000"))
        self.assertEqual(d["lead"], "디비증권")
        self.assertEqual(d["shares"], "1,000,000")

    def test_amendment_picks_upcoming(self):
        d = forward.parse_doc(DOC_AMEND, self.T)
        self.assertEqual(d["subscr"], (date(2026, 8, 5), date(2026, 8, 6)))
        self.assertEqual(d["pay"], date(2026, 8, 10))
        self.assertEqual(d["shares"], "2,000,000")

    def test_no_subscr_table(self):
        self.assertIsNone(forward.parse_doc("본문에 청약기일 표가 없는 문서", self.T))


class TestSaneAndUpcoming(unittest.TestCase):
    T = date(2026, 7, 8)

    def test_sane_filters_past(self):
        recs = [
            forward.build_record(
                name="지난건", start=date(2026, 7, 1), end=date(2026, 7, 2), source="dart"
            ),
            forward.build_record(
                name="예정건", start=date(2026, 7, 13), end=date(2026, 7, 14), source="dart"
            ),
        ]
        good = forward._sane(recs, self.T)
        self.assertEqual([r["name"] for r in good], ["예정건"])

    def test_fetch_no_key(self):
        """OPENDART_KEY 없으면 []를 돌려 비치명(data.py가 KIS로 계속)."""
        import os

        saved = os.environ.pop("OPENDART_KEY", None)
        try:
            self.assertEqual(forward.fetch_dart(self.T), [])
            self.assertEqual(forward.fetch_upcoming(self.T), [])
        finally:
            if saved is not None:
                os.environ["OPENDART_KEY"] = saved


if __name__ == "__main__":
    unittest.main()
