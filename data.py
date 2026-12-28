"""KIS 오픈API 수집기 — 공모주(pub-offer)·실권주(forfeit) 청약 일정.

- 토큰: 인메모리 + 파일 캐시(재시작 시 재발급 방지), 만료 5분 전 재발급,
  발급 실패 시 60초부터 지수 백오프 (발급은 1분당 1회 제한).
- 데이터: TTL 30분 인메모리 캐시 + stale-while-revalidate(중복 갱신 방지 락).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv

import forward

APP_DIR = Path(__file__).resolve().parent
load_dotenv(APP_DIR / ".env")

BASE = "https://openapi.koreainvestment.com:9443"
PATH_PUB = "/uapi/domestic-stock/v1/ksdinfo/pub-offer"
PATH_FORFEIT = "/uapi/domestic-stock/v1/ksdinfo/forfeit"
TR_PUB = "HHKDB669108C0"
TR_FORFEIT = "HHKDB669109C0"

KST = ZoneInfo("Asia/Seoul")
# Keep the short-lived token outside version control.
TOKEN_FILE = APP_DIR / ".kis_token.json"
TTL_SECONDS = 30 * 60
RANGE_PAST_DAYS = 30
RANGE_FUTURE_DAYS = 90


def now_kst() -> datetime:
    return datetime.now(KST)


def today_kst() -> date:
    return now_kst().date()


_NAME_NORM_RE = re.compile(r"\([^)]*\)|주식회사|[\s·,./\-]")


def _norm_name(s: str) -> str:
    """종목명 정규화 — 괄호(구.·(주) 등)·'주식회사'·공백/구두점 제거 후 소문자.
    KIS(확정)와 forward(예정)의 표기차로 인한 병합 실패(중복 카드)를 줄인다."""
    return _NAME_NORM_RE.sub("", s or "").lower()


_DATE_RE = re.compile(r"(\d{4})\s*[./\-]?\s*(\d{1,2})\s*[./\-]?\s*(\d{1,2})")


def parse_date(s: str | None) -> date | None:
    """'2026.06.30' / '2026/06/30' / '20260630' 등 단일 날짜 → date. 실패 시 None."""
    if not s:
        return None
    m = _DATE_RE.search(s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_period(s: str | None) -> tuple[date, date] | None:
    """청약기간 문자열 → (시작일, 종료일).

    허용 포맷: '2026.06.30~2026.07.01', '2026/06/30 ~ 2026/07/01',
    '20260630~20260701', 단일 날짜(시작=종료). 실패 시 None(원문 그대로 노출용).
    """
    if not s or not s.strip():
        return None
    s = s.replace("∼", "~").replace("～", "~")
    if "~" in s:
        left, _, right = s.partition("~")
        d1, d2 = parse_date(left), parse_date(right)
        if d1 and d2 and d1 <= d2:
            return (d1, d2)
        return None
    d = parse_date(s)
    return (d, d) if d else None


def fmt_num(s: str | None, suffix: str = "") -> str:
    """좌측 공백 trim + 천단위 콤마. 숫자가 아니면 trim한 원문 그대로."""
    t = (s or "").strip().replace(",", "")
    if t.isdigit():
        return f"{int(t):,}{suffix}"
    return (s or "").strip()


def fmt_date(d: date | None, raw: str = "") -> str:
    if d:
        return d.strftime("%Y.%m.%d")
    return raw.strip()


def normalize(raw: dict) -> dict:
    """KIS 원시 레코드 → 내부 표준 레코드 (파싱 실패 시 원문 보존)."""
    subscr_raw = (raw.get("subscr_dt") or "").strip()
    period = parse_period(subscr_raw)
    list_raw = (raw.get("list_dt") or "").strip()
    list_d = parse_date(list_raw)
    price_t = (raw.get("fix_subscr_pri") or "").strip()
    assign_t = (raw.get("assign_stk_qty") or "").strip()
    return {
        "name": (raw.get("isin_name") or "").strip(),
        "code": (raw.get("sht_cd") or "").strip(),
        "price": ("미정" if price_t in ("", "0") else fmt_num(price_t, "원")),
        "face_value": fmt_num(raw.get("face_value"), "원"),
        "subscr_raw": subscr_raw,
        "subscr_start": period[0] if period else None,
        "subscr_end": period[1] if period else None,
        "pay_dt": parse_date(raw.get("pay_dt")),
        "pay_raw": (raw.get("pay_dt") or "").strip(),
        "refund_dt": parse_date(raw.get("refund_dt")),
        "refund_raw": (raw.get("refund_dt") or "").strip(),
        "list_dt": list_d,
        "list_label": (fmt_date(list_d) if list_d else "상장일 미정"),
        "lead_mgr": (raw.get("lead_mgr") or "").strip() or "-",
        "assign_stk_qty": ("미정" if assign_t in ("", "0") else fmt_num(assign_t, "주")),
        "record_date": (raw.get("record_date") or "").strip(),
        "source": "kis",
    }


def normalize_forfeit(raw: dict) -> dict:
    """실권주 레코드(HHKDB669109C0) → 표준 레코드.

    실측 필드: record_date, sht_cd, isin_name, subscr_dt, subscr_price(제로패딩),
    subscr_stk_qty, refund_dt, list_dt, lead_mgr — 공모주와 스키마가 다름.
    """
    subscr_raw = (raw.get("subscr_dt") or "").strip()
    period = parse_period(subscr_raw)
    list_raw = (raw.get("list_dt") or "").strip()
    list_d = parse_date(list_raw)
    price_t = (raw.get("subscr_price") or "").strip().lstrip("0") or "0"
    return {
        "name": (raw.get("isin_name") or "").strip(),
        "code": (raw.get("sht_cd") or "").strip(),
        "price": ("미정" if price_t == "0" else fmt_num(price_t, "원")),
        "subscr_raw": subscr_raw,
        "subscr_start": period[0] if period else None,
        "subscr_end": period[1] if period else None,
        "refund_dt": parse_date(raw.get("refund_dt")),
        "refund_raw": (raw.get("refund_dt") or "").strip(),
        "list_dt": list_d,
        "list_label": (fmt_date(list_d) if list_d else "상장일 미정"),
        "lead_mgr": (raw.get("lead_mgr") or "").strip() or "-",
        "subscr_stk_qty": fmt_num(raw.get("subscr_stk_qty"), "주"),
        "record_date": (raw.get("record_date") or "").strip(),
    }


class TokenManager:
    """access_token 인메모리+파일 캐시. 발급 1분당 1회 제한 → 실패 시 지수 백오프."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at: datetime | None = None
        self._backoff_until = 0.0
        self._backoff = 60.0
        self._load_file()

    def _valid(self, margin_min: int = 5) -> bool:
        return bool(
            self._token
            and self._expires_at
            and now_kst() < self._expires_at - timedelta(minutes=margin_min)
        )

    def _load_file(self) -> None:
        try:
            d = json.loads(TOKEN_FILE.read_text("utf-8"))
            exp = datetime.fromisoformat(d["expires_at"])
            if exp > now_kst() + timedelta(minutes=10):
                self._token, self._expires_at = d["token"], exp
        except Exception:
            pass

    def _save_file(self) -> None:
        try:
            TOKEN_FILE.write_text(
                json.dumps({"token": self._token, "expires_at": self._expires_at.isoformat()}),
                "utf-8",
            )
        except Exception:
            pass

    def get(self) -> str:
        with self._lock:
            if self._valid():
                return self._token  # type: ignore[return-value]
            if time.monotonic() < self._backoff_until:
                if self._valid(margin_min=0):
                    return self._token
                raise RuntimeError("토큰 재발급 대기 중(발급 제한 백오프)")
            try:
                self._issue()
                self._backoff = 60.0
                return self._token  # type: ignore[return-value]
            except Exception:
                self._backoff_until = time.monotonic() + self._backoff
                self._backoff = min(self._backoff * 2, 600.0)
                if self._valid(margin_min=0):
                    return self._token  # type: ignore[return-value]
                raise

    def _issue(self) -> None:
        app_key = os.environ.get("KIS_APP_KEY")
        app_secret = os.environ.get("KIS_APP_SECRET")
        if not app_key or not app_secret:
            raise RuntimeError("KIS_APP_KEY/KIS_APP_SECRET 환경변수가 없습니다")
        r = httpx.post(
            f"{BASE}/oauth2/tokenP",
            json={"grant_type": "client_credentials", "appkey": app_key, "appsecret": app_secret},
            timeout=15,
        )
        r.raise_for_status()
        d = r.json()
        token = d.get("access_token")
        if not token:
            raise RuntimeError(f"토큰 발급 실패: {d.get('error_code', '')}")
        self._token = token
        self._expires_at = now_kst() + timedelta(seconds=int(d.get("expires_in", 86400)))
        self._save_file()


TOKENS = TokenManager()


def _fetch(tr_id: str, path: str) -> list[dict]:
    token = TOKENS.get()
    today = today_kst()
    headers = {
        "authorization": f"Bearer {token}",
        "appkey": os.environ.get("KIS_APP_KEY", ""),
        "appsecret": os.environ.get("KIS_APP_SECRET", ""),
        "tr_id": tr_id,
        "custtype": "P",
    }
    params = {
        "SHT_CD": "",
        "CTS": "",
        "F_DT": (today - timedelta(days=RANGE_PAST_DAYS)).strftime("%Y%m%d"),
        "T_DT": (today + timedelta(days=RANGE_FUTURE_DAYS)).strftime("%Y%m%d"),
    }
    r = httpx.get(f"{BASE}{path}", params=params, headers=headers, timeout=15)
    r.raise_for_status()
    d = r.json()
    if d.get("rt_cd") != "0":
        raise RuntimeError(f"API 오류 rt_cd={d.get('rt_cd')} {str(d.get('msg1', '')).strip()}")
    return d.get("output1") or []


class Cache:
    """인메모리 캐시. TTL 만료 시 옛 데이터로 즉답 + 백그라운드 갱신."""

    def __init__(self) -> None:
        self._swap_lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self.ipos: list[dict] = []
        self.forfeits: list[dict] = []
        self.updated_at: datetime | None = None
        self.last_error: str | None = None

    @property
    def ready(self) -> bool:
        return self.updated_at is not None

    def is_stale(self) -> bool:
        return not self.updated_at or (now_kst() - self.updated_at).total_seconds() > TTL_SECONDS

    # Allow only one writer while serving the previous snapshot.
    def refresh(self) -> bool:
        """실 수집. 이미 다른 스레드가 갱신 중이면 즉시 반환(중복 방지).

        KIS(확정/진행)와 DART(예정)은 독립적으로 수집한다. 한쪽이 실패해도 다른 쪽 데이터로
        응답 — 특히 비수기엔 KIS가 비거나 500(F_DT가 마지막 등록일 초과)을 내도 DART의 예정
        건은 살아야 하므로 결합하지 않는다. 둘 다 실패할 때만 실패로 처리(기존 캐시 유지).
        """
        if not self._refresh_lock.acquire(blocking=False):
            return False
        try:
            kis_ipos: list[dict] = []
            forfeits: list[dict] = []
            kis_err: str | None = None
            try:
                kis_ipos = [normalize(r) for r in _fetch(TR_PUB, PATH_PUB)]
                time.sleep(0.25)
                forfeits = [normalize_forfeit(r) for r in _fetch(TR_FORFEIT, PATH_FORFEIT)]
            except Exception as e:
                kis_err = str(e)[:200]

            fwd: list[dict] = []
            try:
                existing = {_norm_name(r["name"]) for r in kis_ipos}
                fwd = [
                    r
                    for r in forward.fetch_upcoming(today_kst())
                    if _norm_name(r["name"]) not in existing
                ]
            except Exception:
                pass

            if kis_err and not fwd and not forfeits:
                self.last_error = kis_err
                return False
            with self._swap_lock:
                self.ipos, self.forfeits = kis_ipos + fwd, forfeits
                self.updated_at = now_kst()
                self.last_error = kis_err
            return True
        finally:
            self._refresh_lock.release()

    def ensure_fresh_async(self) -> None:
        """stale이면 백그라운드 갱신 트리거. 호출부는 기존 데이터로 즉답."""
        if self.is_stale():
            threading.Thread(target=self.refresh, daemon=True).start()

    def start_warmup(self) -> None:
        """서버 시작 시 백그라운드 웜업. 실패 시 지수 백오프로 재시도."""

        def loop() -> None:
            delay = 5.0
            while not self.ready:
                if self.refresh():
                    return
                time.sleep(delay)
                delay = min(delay * 2, 300.0)

        threading.Thread(target=loop, daemon=True).start()


CACHE = Cache()


def week_range(today: date) -> tuple[date, date]:
    """오늘이 속한 주의 (월요일, 일요일)."""
    mon = today - timedelta(days=today.weekday())
    return mon, mon + timedelta(days=6)


def filter_upcoming(recs: list[dict], today: date, days: int) -> list[dict]:
    """오늘 기준 days일 내 청약 시작 예정 또는 진행 중(마감 전)인 레코드, 청약시작일순."""
    limit = today + timedelta(days=days)
    sel = [
        r
        for r in recs
        if r.get("subscr_start")
        and r.get("subscr_end")
        and r["subscr_end"] >= today
        and r["subscr_start"] <= limit
    ]
    sel.sort(key=lambda r: (r["subscr_start"], r["name"]))
    return sel


def filter_week(recs: list[dict], today: date) -> list[dict]:
    """이번 주(월~일)와 청약기간이 겹치는 레코드, 청약시작일순."""
    mon, sun = week_range(today)
    sel = [
        r
        for r in recs
        if r.get("subscr_start")
        and r.get("subscr_end")
        and r["subscr_start"] <= sun
        and r["subscr_end"] >= mon
    ]
    sel.sort(key=lambda r: (r["subscr_start"], r["name"]))
    return sel


def next_upcoming(recs: list[dict], today: date) -> dict | None:
    """오늘 이후 청약 시작이 가장 가까운 레코드 (없으면 None)."""
    fut = [r for r in recs if r.get("subscr_start") and r["subscr_start"] > today]
    return min(fut, key=lambda r: r["subscr_start"]) if fut else None


def last_closed(recs: list[dict], today: date) -> dict | None:
    """가장 최근에 청약을 마감한 레코드 (없으면 None) — 향후 0건일 때 참고 정보용."""
    past = [r for r in recs if r.get("subscr_end") and r["subscr_end"] < today]
    return (
        max(past, key=lambda r: (r["subscr_end"], r.get("subscr_start") or r["subscr_end"]))
        if past
        else None
    )


_WS = re.compile(r"\s+")


def find_record(recs: list[dict], query: str) -> tuple[dict | None, list[dict]]:
    """종목코드 정확일치 우선, 아니면 종목명 부분일치. (대표 1건, 그 외 후보들).

    사용자 입력은 upstream에 전달하지 않고 인메모리 목록 필터에만 사용.
    """
    q = _WS.sub("", query or "").lower()
    if not q:
        return None, []
    exact = [r for r in recs if r["code"].lower() == q]
    if exact:
        return exact[0], []
    matches = [r for r in recs if q in _WS.sub("", r["name"]).lower()]
    if not matches:
        return None, []
    matches.sort(
        key=lambda r: (r.get("subscr_start") is None, r.get("subscr_start") or date.min), reverse=False
    )

    today = today_kst()
    upcoming = [r for r in matches if r.get("subscr_end") and r["subscr_end"] >= today]
    if upcoming:
        best = upcoming[0]
    else:
        parsed = [r for r in matches if r.get("subscr_start")]
        best = parsed[-1] if parsed else matches[-1]
    rest = [r for r in matches if r is not best]
    return best, rest
