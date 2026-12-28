"""공모주 캘린더 MCP 서버 — 청약 일정 정보 제공 전용 (투자 권유·추천 없음)."""

from __future__ import annotations

import os

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

import cards
import data

mcp = FastMCP(
    "공모주 캘린더(IPO Calendar)",
    instructions=(
        "공모주 캘린더(IPO Calendar) — 국내 공모주·실권주 청약 일정 정보를 제공하는 서버예요. "
        "다가오는 청약 일정(upcoming_ipos), 이번 주 요약(this_week_ipos), 종목 상세(ipo_detail), "
        "실권주 일정(forfeit_schedule), 청약 시작일 캘린더 등록 정보(save_to_calendar)를 제공해요. "
        "일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않아요. "
        "출처: 확정·진행 청약은 한국투자증권 오픈API(한국예탁결제원), 예정 청약은 금융감독원 전자공시(DART) 증권신고서 기준."
    ),
)


_RO = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False, "idempotentHint": True}

NOT_READY = "아직 공모주 일정 데이터를 준비하고 있어요 (서버 웜업 중)."
ERROR_MSG = "일시적으로 데이터를 불러오지 못했어요."

KSD_NOTE = (
    "예정 청약도 함께 보여드려요. 다만 확정공모가는 수요예측 마감 후 정해져서, "
    "그 전에는 희망공모가 밴드로 안내해요."
)


def _snapshot() -> data.Cache:
    data.CACHE.ensure_fresh_async()
    return data.CACHE


def _not_ready_reply() -> str:

    if data.CACHE.last_error:
        action = "데이터 제공처 연결이 지연되고 있어요. 잠시 후 같은 질문을 다시 해주세요."
    else:
        action = "약 10~20초 뒤에 같은 질문을 다시 해주세요."
    return cards.guard_24kb(NOT_READY, [], cards.footer(None, action))


def _clamp_echo(s: str | None, limit: int = 50) -> str:
    """사용자 입력 에코용 클램프 — 초장문 입력이 24KB 가드의 바이트 절단(푸터 소실)을 유발하지 않도록."""
    q = (s or "").strip()
    return (q[:limit] + "…") if len(q) > limit else q


def _label(rec: dict) -> str:
    """'종목명 (코드)' — 상장 전(코드 없음, 예정 종목)이면 '(공모 예정)'."""
    code = (rec.get("code") or "").strip()
    return f"{rec['name']} ({code})" if code else f"{rec['name']} (공모 예정)"


def _error_reply() -> str:
    return cards.guard_24kb(
        ERROR_MSG,
        [],
        cards.footer(
            data.CACHE.updated_at,
            "잠시 후 다시 시도해 주세요. 계속 실패하면 기간을 바꿔 다시 물어봐 주세요.",
        ),
    )


def _nearest_line(recs: list[dict], today) -> str:
    nxt = data.next_upcoming(recs, today)
    if not nxt:
        return "현재 조회 범위(향후 90일)에는 예정된 청약이 없어요."
    d = (nxt["subscr_start"] - today).days
    return f"가장 가까운 청약은 **{_label(nxt)}** — {cards.period_label(nxt)} 시작 (D-{d})이에요."


@mcp.tool(annotations={"title": "다가오는 청약 일정", **_RO})
def upcoming_ipos(days: int = 14) -> str:
    """[따상 - 공모주 일정] 다가오는 공모주 청약 일정. Upcoming IPO subscription calendar for the next N days.

    [언제 호출 / When] "앞으로 2주 청약 일정 정리해줘", "다가오는 공모주 뭐 있어?",
    "이번 달 공모주 알려줘", "upcoming IPO schedule" 등 기간 기반 청약 일정 질문.
    "가장 가까운 청약"을 물을 때도 이 도구를 먼저 호출하면 첫 카드가 가장 가까운 종목입니다.

    [파라미터 / Params] days (int, 기본 14, 허용 1~90): 오늘부터 며칠 뒤까지의
    청약 시작/진행 종목을 볼지. "2주"→14, "한 달"→30.

    [호출 금지 / Do NOT call] 특정 한 종목의 상세(환불일·납입일·자본금)는 ipo_detail,
    "이번 주"로 한정한 질문은 this_week_ipos, 실권주 청약은 forfeit_schedule 사용.
    일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않습니다.
    """
    try:
        snap = _snapshot()
        if not snap.ready:
            return _not_ready_reply()
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = 14
        note = ""
        if not 1 <= days <= 90:
            days = min(max(days, 1), 90)
            note = f"(조회 기간은 1~90일만 지원해서 {days}일 기준으로 보여드려요)\n"
        today = data.today_kst()
        sel = data.filter_upcoming(snap.ipos, today, days)
        if not sel:
            header = f"{note}앞으로 {days}일 안에 청약이 예정된 공모주가 없어요.\n{KSD_NOTE}"
            nxt = data.next_upcoming(snap.ipos, today)
            if nxt:
                d = (nxt["subscr_start"] - today).days
                action = (
                    f"가장 가까운 청약은 **{_label(nxt)}** — "
                    f"{cards.period_label(nxt)} 시작 (D-{d})이에요. "
                    '다음 행동: 기간을 늘려 다시 물어보세요 (예: "한 달 안 공모주 일정").'
                )
            else:
                action = (
                    "현재 조회 범위(향후 90일) 전체에도 예정된 청약이 없어요. "
                    '다음 행동: "실권주 청약 일정"을 확인해 보시거나, 일정은 수시로 갱신되니 며칠 뒤 다시 물어봐 주세요.'
                )
                recent = data.last_closed(snap.ipos, today)
                if recent:
                    header += "\n\n참고로, 가장 최근에 청약을 마감한 종목 정보예요:"
                    tail = cards.footer(snap.updated_at, action)
                    return cards.guard_24kb(header, [cards.ipo_detail_card(recent, today)], tail)
            tail = cards.footer(snap.updated_at, action)
            return cards.guard_24kb(header, [], tail)
        header = f"{note}앞으로 {days}일 안에 청약하는 공모주 {len(sel)}건이에요. (청약시작일순)"
        shown = sel[: cards.MAX_CARDS]
        card_list = [cards.ipo_card(r, today) for r in shown]
        overflow = ""
        if len(sel) > cards.MAX_CARDS:
            overflow = f'…외 {len(sel) - cards.MAX_CARDS}건이 더 있어요. 기간을 좁혀보세요 (예: "이번 주 공모주").'
        tail = ((overflow + "\n\n") if overflow else "") + cards.footer(
            snap.updated_at,
            '다음 행동: 종목 상세(환불일·납입일)는 종목명이나 코드로 물어보세요. 예: "'
            + shown[0]["name"]
            + ' 상세"',
        )
        return cards.guard_24kb(header, card_list, tail)
    except Exception:
        return _error_reply()


@mcp.tool(annotations={"title": "공모주 종목 상세", **_RO})
def ipo_detail(name_or_code: str | int) -> str:
    """[따상 - 공모주 일정] 공모주 한 종목의 상세 정보. Detail of a single IPO by name (partial match) or 6-digit code (exact).

    [언제 호출 / When] "레메디 공모주 상세", "387690 환불일 알려줘",
    "그 종목 납입일이랑 공모가는?" 등 특정 한 종목의 확정공모가·청약기간·납입일·
    환불일·상장일·주간사·액면가·배정주식수를 물을 때.

    [파라미터 / Params] name_or_code (str, 필수): 종목명 일부(부분일치) 또는
    종목코드(정확일치). 예: "레메디", "387690".

    [호출 금지 / Do NOT call] 여러 종목의 일정 나열은 upcoming_ipos 또는 this_week_ipos.
    일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않습니다.
    """
    try:
        name_or_code = str(name_or_code).strip()
        snap = _snapshot()
        if not snap.ready:
            return _not_ready_reply()
        today = data.today_kst()
        best, rest = data.find_record(snap.ipos, name_or_code)
        if not best:
            names = [_label(r) for r in data.filter_upcoming(snap.ipos, today, 90)]
            if not names:
                names = [_label(r) for r in snap.ipos[:10]]
            header = f'"{_clamp_echo(name_or_code) or "(빈 입력)"}" 종목을 지금 조회 가능한 일정에서 찾지 못했어요.'
            hint = "현재 조회 가능한 종목: " + (", ".join(names[:10]) if names else "없음")
            tail = cards.footer(
                snap.updated_at,
                "다음 행동: 위 목록의 종목명 일부나 6자리 코드로 다시 물어봐 주세요.",
            )
            return cards.guard_24kb(header, [hint], tail)
        header = f"{_label(best)} 공모주 상세 정보예요."
        card_list = [cards.ipo_detail_card(best, today)]
        if rest:
            card_list.append("같은 이름으로 검색된 다른 종목: " + ", ".join(_label(r) for r in rest[:5]))
        tail = cards.footer(
            snap.updated_at,
            '다음 행동: 다른 일정이 궁금하면 "이번 주 공모주" 또는 "앞으로 2주 청약 일정"이라고 물어보세요.',
        )
        return cards.guard_24kb(header, card_list, tail)
    except Exception:
        return _error_reply()


@mcp.tool(annotations={"title": "이번 주 청약 요약", **_RO})
def this_week_ipos(days: int | None = None) -> str:
    """[따상 - 공모주 일정] 이번 주(월~일) 공모주 청약 시작·마감 요약. This week's IPO subscriptions (Mon-Sun).

    [언제 호출 / When] "이번 주 공모주 청약 뭐 있어?", "이번 주 청약 일정",
    "요번주 공모주", "IPOs this week" 등 이번 주로 한정한 질문.
    파라미터 없이 물어도 기본 요약을 반환하는 콜드스타트용 기본 도구입니다.

    [파라미터 / Params] days (int, 옵션): 받아도 무시되며 항상 이번 주(월~일) 고정.
    기간을 지정하려면 upcoming_ipos를 사용하세요.

    [호출 금지 / Do NOT call] 2주·한 달 등 더 긴 기간은 upcoming_ipos(days),
    특정 종목 상세는 ipo_detail, 실권주는 forfeit_schedule 사용.
    일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않습니다.
    """
    del days
    try:
        snap = _snapshot()
        if not snap.ready:
            return _not_ready_reply()
        today = data.today_kst()
        mon, sun = data.week_range(today)
        sel = data.filter_week(snap.ipos, today)
        week_str = f"{mon.strftime('%m.%d')}~{sun.strftime('%m.%d')}"
        if not sel:
            header = f"이번 주({week_str})는 청약하는 공모주가 없어요.\n{KSD_NOTE}"
            nxt = data.next_upcoming(snap.ipos, today)
            if nxt:
                action = (
                    _nearest_line(snap.ipos, today)
                    + ' 다음 행동: "앞으로 한 달 청약 일정"이라고 물어보면 더 넓게 볼 수 있어요.'
                )
            else:
                action = (
                    "현재 조회 범위(향후 90일) 전체에도 예정된 청약이 없어요. "
                    '다음 행동: "실권주 청약 일정"을 확인해 보시거나, 일정은 수시로 갱신되니 며칠 뒤 다시 물어봐 주세요.'
                )
                recent = data.last_closed(snap.ipos, today)
                if recent:
                    header += "\n\n참고로, 가장 최근에 청약을 마감한 종목 정보예요:"
                    tail = cards.footer(snap.updated_at, action)
                    return cards.guard_24kb(header, [cards.ipo_detail_card(recent, today)], tail)
            tail = cards.footer(snap.updated_at, action)
            return cards.guard_24kb(header, [], tail)
        header = f"이번 주({week_str}) 청약 공모주 {len(sel)}건이에요."
        shown = sel[: cards.MAX_CARDS]
        card_list = [cards.ipo_card(r, today) for r in shown]
        overflow = (
            f"…외 {len(sel) - cards.MAX_CARDS}건이 더 있어요." if len(sel) > cards.MAX_CARDS else ""
        )
        tail = ((overflow + "\n\n") if overflow else "") + cards.footer(
            snap.updated_at,
            '다음 행동: 종목 상세(환불일·납입일)는 종목명으로 물어보세요. 예: "'
            + shown[0]["name"]
            + ' 상세"',
        )
        return cards.guard_24kb(header, card_list, tail)
    except Exception:
        return _error_reply()


@mcp.tool(annotations={"title": "실권주 청약 일정", **_RO})
def forfeit_schedule(days: int = 30) -> str:
    """[따상 - 공모주 일정] 실권주 청약 일정. Forfeited-share (rights offering leftover) subscription schedule.

    [언제 호출 / When] "실권주 청약 일정 알려줘", "실권주 뭐 있어?",
    "일반공모 실권주" 등 '실권주'가 언급된 질문. 실권주는 유상증자에서 기존 주주가
    청약하지 않아 남은 주식을 일반 투자자에게 다시 청약받는 절차입니다.

    [파라미터 / Params] days (int, 기본 30, 허용 1~90): 오늘부터 며칠 뒤까지 볼지.

    [호출 금지 / Do NOT call] 신규 상장 공모주(IPO) 일정은 upcoming_ipos /
    this_week_ipos, 특정 공모주 상세는 ipo_detail 사용.
    일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않습니다.
    """
    try:
        snap = _snapshot()
        if not snap.ready:
            return _not_ready_reply()
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = 30
        note = ""
        if not 1 <= days <= 90:
            days = min(max(days, 1), 90)
            note = f"(조회 기간은 1~90일만 지원해서 {days}일 기준으로 보여드려요)\n"
        today = data.today_kst()
        intro = "실권주란 유상증자에서 기존 주주가 청약하지 않아 남은 주식을 일반 투자자에게 다시 청약받는 것을 말해요."
        sel = data.filter_upcoming(snap.forfeits, today, days)
        if not sel:
            header = f"{note}앞으로 {days}일 안에 예정된 실권주 청약이 없어요.\n{intro}"
            tail = cards.footer(
                snap.updated_at,
                '다음 행동: 실권주 청약은 자주 있지 않아요. 일반 공모주 일정은 "이번 주 공모주"라고 물어보세요.',
            )
            return cards.guard_24kb(header, [], tail)
        header = f"{note}앞으로 {days}일 안 실권주 청약 {len(sel)}건이에요.\n{intro}"
        shown = sel[: cards.MAX_CARDS]
        card_list = [cards.forfeit_card(r, today) for r in shown]
        overflow = (
            f"…외 {len(sel) - cards.MAX_CARDS}건이 더 있어요. 기간을 좁혀보세요."
            if len(sel) > cards.MAX_CARDS
            else ""
        )
        tail = ((overflow + "\n\n") if overflow else "") + cards.footer(
            snap.updated_at,
            '다음 행동: 일반 공모주 일정은 "앞으로 2주 청약 일정"이라고 물어보세요.',
        )
        return cards.guard_24kb(header, card_list, tail)
    except Exception:
        return _error_reply()


@mcp.tool(annotations={"title": "청약 시작일 일정 만들기", **_RO})
def save_to_calendar(name_or_code: str | int) -> str:
    """[따상 - 공모주 일정] 관심 공모주의 청약 시작일 알림용 일정 정보 만들기 — Build a calendar entry (title/date/memo) for an IPO's subscription start date.

    [언제 호출 / When] "이 종목 청약 시작일 캘린더에 등록해줘", "레메디 청약 알림 만들어줘",
    "잊지 않게 일정 잡아줘" 등 특정 종목의 청약 시작일을 기억하거나 일정으로 등록하고 싶을 때.

    [파라미터 / Params] name_or_code (str, 필수): 종목명 일부(부분일치) 또는
    6자리 종목코드(정확일치). 예: "레메디", "387690".

    [호출 금지 / Do NOT call] 청약 시작일이 이미 지났거나 일정 미정인 종목 — 이 도구가 정중히 거절합니다.
    일정 나열은 upcoming_ipos/this_week_ipos, 종목 상세는 ipo_detail 사용.
    일정 정보 제공 전용이며 매수 추천이나 수익 전망은 제공하지 않습니다.
    """
    try:
        name_or_code = str(name_or_code).strip()
        snap = _snapshot()
        if not snap.ready:
            return _not_ready_reply()
        today = data.today_kst()
        best, _rest = data.find_record(snap.ipos, name_or_code)
        if not best:
            header = (
                f'"{_clamp_echo(name_or_code) or "(빈 입력)"}" 종목을 찾지 못해 일정을 만들 수 없어요.'
            )
            tail = cards.footer(
                snap.updated_at,
                '다음 행동: 먼저 "이번 주 공모주"나 "앞으로 2주 청약 일정"으로 종목을 찾은 뒤 다시 요청해 주세요.',
            )
            return cards.guard_24kb(header, [], tail)
        name, code = best["name"], best["code"]
        start = best.get("subscr_start")
        end = best.get("subscr_end")

        if not start:
            header = f"{name} ({code})은(는) 청약기간이 아직 확정되지 않아 일정을 만들지 않았어요."
            tail = cards.footer(
                snap.updated_at,
                "다음 행동: 일정이 확정된 뒤 다시 요청해 주세요. 상세는 종목명으로 물어보세요.",
            )
            return cards.guard_24kb(header, [], tail)
        if start < today:
            if end and end >= today:
                header = (
                    f"{name} ({code})은(는) 청약이 이미 {start.strftime('%Y.%m.%d')}에 시작돼서 "
                    f"시작일 알림 일정은 만들지 않았어요. 마감은 {end.strftime('%Y.%m.%d')}이에요."
                )
            else:
                header = f"{name} ({code})은(는) 청약기간({cards.period_label(best)})이 이미 지나서 일정을 만들지 않았어요."
            tail = cards.footer(
                snap.updated_at, '다음 행동: 다가오는 종목은 "앞으로 2주 청약 일정"으로 확인해 보세요.'
            )
            return cards.guard_24kb(header, [], tail)
        price_txt = best["price"]
        if best["price"] == "미정" and best.get("price_band"):
            price_txt = f"미정(희망 {best['price_band']})"
        memo = (
            f"청약기간 {cards.period_label(best)} · 확정공모가 {price_txt} · 주간사 {best['lead_mgr']}"
        )
        header = '톡캘린더에 등록할 일정 정보를 준비했어요. 아래 내용으로 "톡캘린더에 등록해 달라"고 말씀해 보세요.'
        body = [
            "\n".join(
                [
                    f"- 일정 제목: [공모주] {name} 청약 시작",
                    f"- 날짜: {start.strftime('%Y-%m-%d')} (청약 시작일, D-{(start - today).days})",
                    f"- 메모: {memo}",
                ]
            )
        ]
        tail = cards.footer(snap.updated_at, "다음 행동: 납입일·환불일 등 상세는 종목명으로 물어보세요.")
        return cards.guard_24kb(header, body, tail)
    except Exception:
        return _error_reply()


@mcp.custom_route("/", methods=["GET"])
async def _root_health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@mcp.custom_route("/health", methods=["GET"])
async def _health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    data.CACHE.start_warmup()
    port = int(os.environ.get("PORT", "8080"))
    mcp.run(
        transport="http",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=port,
        path="/mcp",
        show_banner=False,
        stateless_http=True,
        host_origin_protection=True,
    )
