"""카드(마크다운) 포맷터 — 첫 줄 결론, 카드 최대 5건, 24KB 하드캡 가드, 고정 푸터."""

from __future__ import annotations

from datetime import date, datetime

MAX_CARDS = 5
HARD_CAP = 24 * 1024  # bytes


# Keep the data source visible when a card is shared.
SOURCE_LINE = (
    "출처: 확정·진행 청약과 상세는 한국투자증권 오픈API(한국예탁결제원), "
    "예정 청약 일정은 금융감독원 전자공시(DART) 증권신고서 기준 · "
    "투자 판단과 책임은 본인에게 있습니다 · 경쟁률/배정 정보는 제공하지 않습니다"
)


def footer(updated_at: datetime | None, next_action: str) -> str:
    ts = updated_at.strftime("%Y-%m-%d %H:%M") if updated_at else "준비 중"
    lines = ["---", SOURCE_LINE, f"데이터 기준시각: {ts} (KST)"]
    if next_action:
        lines.append(next_action)
    return "\n".join(lines)


def guard_24kb(header: str, cards: list[str], tail: str) -> str:
    """헤더+카드+푸터를 합쳐 24KB 미만을 보장. 초과 시 카드를 뒤에서부터 제거."""

    def render(cs: list[str]) -> str:
        return "\n\n".join(p for p in ([header] + cs + [tail]) if p)

    cs = list(cards)
    text = render(cs)
    while len(text.encode("utf-8")) >= HARD_CAP and cs:
        cs.pop()
        cs_note = f"(응답 크기 제한으로 {len(cards) - len(cs)}건을 생략했어요)"
        text = render(cs + [cs_note])
    if len(text.encode("utf-8")) >= HARD_CAP:
        cut = text.encode("utf-8")[: HARD_CAP - 64]
        text = cut.decode("utf-8", errors="ignore") + "\n…(생략)"
    return text


def dday_label(start: date | None, end: date | None, today: date) -> str:
    """청약 일정 상태 라벨. D-day 계산은 test_units.py로 검증."""
    if not start:
        return ""
    if start > today:
        n = (start - today).days
        return f"청약 시작 D-{n}"
    if end and end >= today:
        return "오늘 마감" if end == today else f"청약 진행 중 (마감 D-{(end - today).days})"
    return "청약 마감"


def period_label(rec: dict) -> str:
    """파싱 성공 시 표준 표기, 실패 시 원문 그대로 노출."""
    if rec.get("subscr_start") and rec.get("subscr_end"):
        return f"{rec['subscr_start'].strftime('%Y.%m.%d')} ~ {rec['subscr_end'].strftime('%Y.%m.%d')}"
    return rec.get("subscr_raw") or "일정 미정"


def _head(rec: dict, label: str) -> str:
    """카드 제목. 종목코드가 있으면 병기, 상장 전(코드 없음)이면 '공모 예정' 표기."""
    code = (rec.get("code") or "").strip()
    title = f"**{rec['name']} ({code})**" if code else f"**{rec['name']}** (공모 예정)"
    return title + (f" — {label}" if label else "")


def _price_line(rec: dict) -> str:
    """확정공모가. 미정이고 희망밴드가 있으면 밴드 병기(수요예측 후 확정 안내)."""
    price = rec.get("price") or "미정"
    band = rec.get("price_band")
    if price == "미정" and band:
        return f"- 공모가: 미정 · 희망밴드 {band} (수요예측 후 확정)"
    return f"- 확정공모가: {price}"


def _refund_str(rec: dict) -> str:
    v = rec.get("refund_dt")
    if v:
        return v.strftime("%Y.%m.%d")
    return (rec.get("refund_raw") or "").strip() or "청약 마감일 기준 예정"


def ipo_card(rec: dict, today: date) -> str:
    label = dday_label(rec.get("subscr_start"), rec.get("subscr_end"), today)
    return "\n".join(
        [
            _head(rec, label),
            _price_line(rec),
            f"- 청약기간: {period_label(rec)}",
            f"- 환불일: {_refund_str(rec)}",
            f"- 주간사: {rec['lead_mgr']}",
            f"- 상장일: {rec['list_label']}",
        ]
    )


def ipo_detail_card(rec: dict, today: date) -> str:
    label = dday_label(rec.get("subscr_start"), rec.get("subscr_end"), today)

    def d(key: str, raw_key: str) -> str:
        v = rec.get(key)
        return v.strftime("%Y.%m.%d") if v else (rec.get(raw_key) or "").strip() or "미정"

    return "\n".join(
        [
            _head(rec, label),
            _price_line(rec),
            f"- 청약기간: {period_label(rec)}",
            f"- 납입일: {d('pay_dt', 'pay_raw')}",
            f"- 환불일: {d('refund_dt', 'refund_raw')}",
            f"- 상장일: {rec['list_label']}",
            f"- 주간사: {rec['lead_mgr']}",
            f"- 액면가: {rec['face_value'] or '-'}",
            f"- 배정주식수: {rec['assign_stk_qty'] or '미정'}",
        ]
    )


def forfeit_card(rec: dict, today: date) -> str:
    label = dday_label(rec.get("subscr_start"), rec.get("subscr_end"), today)
    head = _head(rec, label)

    refund = (
        rec["refund_dt"].strftime("%Y.%m.%d")
        if rec.get("refund_dt")
        else (rec.get("refund_raw") or "미정")
    )
    return "\n".join(
        [
            head,
            f"- 청약가: {rec['price']}",
            f"- 청약기간: {period_label(rec)}",
            f"- 청약주식수: {rec['subscr_stk_qty'] or '-'}",
            f"- 환불일: {refund}",
            f"- 상장(변경상장)일: {rec['list_label']}",
            f"- 주간사: {rec['lead_mgr']}",
        ]
    )
