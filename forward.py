"""공모주 예정(forward-looking) 청약 일정 수집 — 금융감독원 전자공시(DART) 공식 OpenAPI.

KIS 예탁원정보(pub-offer) API는 예탁결제원(KSD)이 청약 시작일 즈음에야 등록하는 후행
소스라 수요예측 단계의 '예정' 청약을 구조적으로 못 보여준다. 그래서 발행사가 법정 제출하는
증권신고서(지분증권)의 원천인 **DART OpenAPI**에서 직접 조회해 '예정' 청약을 수집한다.

- 출처: 금융감독원 전자공시시스템(DART) OpenAPI. 원천 = 발행사 증권신고서(공개 법정공시).
  민간 사이트 크롤 없음. 무료 인증키(환경변수 OPENDART_KEY) 필요.
- 흐름: list.json(발행공시 지분증권 C001 최근 접수분) → corp_cls 'E'(비상장=신규상장 IPO)
  회사별 최신 신고서 접수번호 → document.xml 본문에서 청약일·납입(환불)일·희망밴드·대표주관·
  공모주식수 파싱.
- 정정 처리: 회사별 최신 접수번호 채택 + 문서 안 여러 청약기일 후보 중 '다가오는(마감 전) 최선'
  선택(정정으로 일정이 연기되면 옛 날짜가 문서에 함께 남아있어 이를 회피).
- 날짜 포맷 2종 대응: '2026.07.13' 및 '2026년 07월 13일'.
- 실패는 비치명: 키 없거나 전부 실패 시 빈 리스트 → data.py가 KIS 데이터로 계속.
- 의존성 0: httpx(기존) + 표준 zipfile/re/os만. 새 라이브러리 없음.
"""

from __future__ import annotations

import io
import logging
import os
import re
import zipfile
from datetime import date, timedelta

import httpx

# HTTP request URLs can include the upstream API key.
logging.getLogger("httpx").setLevel(logging.WARNING)

TIMEOUT = 15.0
MAX_DOCS = 20
LIST_WINDOW_DAYS = 75
_DART = "https://opendart.fss.or.kr/api"


def _num(v, suffix: str = "") -> str:
    """int|str|None → 천단위 콤마 숫자(+접미). 0/음수/비숫자는 빈 문자열."""
    if v is None:
        return ""
    t = str(v).strip().replace(",", "")
    if not t:
        return ""
    try:
        n = int(float(t))
    except ValueError:
        return ""
    return f"{n:,}{suffix}" if n > 0 else ""


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def build_record(
    *,
    name: str,
    start: date,
    end: date,
    source: str,
    code: str = "",
    price=None,
    band=None,
    pay: date | None = None,
    refund: date | None = None,
    list_d: date | None = None,
    lead: str | None = None,
    shares=None,
    face=None,
) -> dict:
    """모든 어댑터의 출력 = data.normalize()와 동일한 18키 정규화 레코드.

    price: 확정공모가(0/None→'미정'). band: (lo, hi)→'lo~hi원'.
    """
    band_str = None
    if band:
        lo, hi = _num(band[0]), _num(band[1])
        if lo and hi:
            band_str = f"{lo}~{hi}원"
    return {
        "name": (name or "").strip(),
        "code": code or "",
        "price": _num(price, "원") or "미정",
        "price_band": band_str,
        "face_value": _num(face, "원"),
        "subscr_raw": f"{start.strftime('%Y.%m.%d')} ~ {end.strftime('%Y.%m.%d')}",
        "subscr_start": start,
        "subscr_end": end,
        "pay_dt": pay,
        "pay_raw": pay.strftime("%Y.%m.%d") if pay else "",
        "refund_dt": refund,
        "refund_raw": refund.strftime("%Y.%m.%d") if refund else "",
        "list_dt": list_d,
        "list_label": (f"{list_d.strftime('%Y.%m.%d')} (상장예정)" if list_d else "상장일 미정"),
        "lead_mgr": (lead or "-").strip() or "-",
        "assign_stk_qty": _num(shares, "주") or "미정",
        "record_date": "",
        "source": source,
    }


_DATE_RE = re.compile(r"(\d{4})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})\s*일?")
_DATE1 = r"\d{4}\s*[.\-년]\s*\d{1,2}\s*[.\-월]\s*\d{1,2}\s*일?"
_RANGE_RE = re.compile(rf"({_DATE1})\s*~\s*({_DATE1})")

_SUBSCR_HDR = re.compile(r"청약기일\s*납입기일\s*청약공고일\s*배정공고일\s*배정기준일")

_BAND_LABEL = re.compile(r"공모\s*희망\s*가액|희망\s*공모\s*가액|공모가액|주당\s*공모가")


def _dates(s: str) -> list[date]:
    out: list[date] = []
    for y, m, d in _DATE_RE.findall(s):
        dt = _safe_date(int(y), int(m), int(d))
        if dt:
            out.append(dt)
    return out


def _one(s: str) -> date | None:
    m = _DATE_RE.search(s)
    return _safe_date(int(m[1]), int(m[2]), int(m[3])) if m else None


def parse_doc(flat: str, today: date, final: bool = False) -> dict | None:
    """증권신고서 본문(태그 제거·공백정규화 텍스트)에서 예정 청약 필드 추출.

    반환: {subscr:(start,end), pay, band:(lo,hi)|None, price, lead, shares} 또는 None(청약일 미검출).
    - 청약기일이 'date ~ date' 범위인지 단일일인지 판별(단일일에서 납입일을 청약종료로 오인 방지).
    - 청약기일 후보가 여러 개(정정 전/후)면 '마감(end)≥today' 중 가장 이른 것, 없으면 가장 늦은 것.
    - final(발행조건확정 신고서)이면 확정공모가도 추출.
    """
    cands: list[tuple[date, date, date | None]] = []
    for m in _SUBSCR_HDR.finditer(flat):
        after = flat[m.end() : m.end() + 160]
        mr = _RANGE_RE.search(after)
        if mr and mr.start() < 40:
            s, e = _one(mr.group(1)), _one(mr.group(2))
            rest = _dates(after[mr.end() :])
            pay = rest[0] if rest else None
        else:
            ds = _dates(after)
            if len(ds) < 2:
                continue
            s = e = ds[0]
            pay = ds[1]
        if s and e and s <= e and (e - s).days <= 7:
            cands.append((s, e, pay))
    if not cands:
        return None
    upcoming = [c for c in cands if c[1] >= today]
    start, end, pay = min(upcoming, key=lambda c: c[0]) if upcoming else max(cands, key=lambda c: c[0])

    band = None
    for lm in _BAND_LABEL.finditer(flat):
        mb = re.search(r"([\d,]{4,})\s*원?\s*~\s*([\d,]{4,})\s*원", flat[lm.end() : lm.end() + 40])
        if mb:
            lo, hi = int(mb.group(1).replace(",", "")), int(mb.group(2).replace(",", ""))
            if 0 < lo < hi <= lo * 5:
                band = (mb.group(1), mb.group(2))
                break

    price = None
    if final:
        mp = re.search(r"확정\s*공모가액?\s*[:\s]*([\d,]{4,})\s*원", flat)
        if mp:
            price = mp.group(1)

    lead = None
    ml = re.search(r"대표주관회사[인]?\s*[:\s]*([가-힣A-Za-z][가-힣A-Za-z0-9]*증권)", flat)
    if ml:
        lead = ml.group(1)

    shares = None
    ms = re.search(r"모집\(매출\)방법\s*보통주\s*([\d,]+)", flat)
    if ms:
        shares = ms.group(1)

    return {
        "subscr": (start, end),
        "pay": pay,
        "band": band,
        "price": price,
        "lead": lead,
        "shares": shares,
    }


def _yyyymmdd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _list_ipo_filings(client: httpx.Client, key: str, today: date) -> list[dict]:
    """발행공시(증권신고 지분증권 C001) 최근 접수분에서 신규상장 IPO 후보를 회사별 최신으로.

    corp_cls 'E'(비상장 기타법인) = 신규상장 IPO. 상장사(K/Y) 유상증자는 제외.
    회사별 최신 접수번호(정정 포함)만 남긴다.
    """
    bgn = _yyyymmdd(today - timedelta(days=LIST_WINDOW_DAYS))
    end = _yyyymmdd(today)
    latest: dict[str, dict] = {}
    for page in range(1, 6):
        r = client.get(
            f"{_DART}/list.json",
            params={
                "crtfc_key": key,
                "bgn_de": bgn,
                "end_de": end,
                "pblntf_detail_ty": "C001",
                "page_no": str(page),
                "page_count": "100",
            },
        )
        r.raise_for_status()
        data = r.json()
        if data.get("status") != "000":
            break
        for it in data.get("list", []) or []:
            if "증권신고서(지분증권)" not in it.get("report_nm", ""):
                continue
            if it.get("corp_cls") != "E":
                continue
            cc, rc = it.get("corp_code"), it.get("rcept_no")
            if cc and rc and (cc not in latest or rc > latest[cc]["rcept_no"]):
                latest[cc] = it
        if page >= int(data.get("total_page", 1)):
            break
    return list(latest.values())


def _fetch_doc(client: httpx.Client, key: str, rcept_no: str) -> str:
    """document.xml(ZIP) → 태그 제거·공백정규화 본문 텍스트."""
    r = client.get(f"{_DART}/document.xml", params={"crtfc_key": key, "rcept_no": rcept_no})
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    raw = z.read(z.namelist()[0])
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp949", "replace")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))


def fetch_dart(today: date, max_docs: int = MAX_DOCS) -> list[dict]:
    """DART 증권신고서 기반 예정 공모주 레코드. 키 없거나 실패 시 [](비치명)."""
    key = os.environ.get("OPENDART_KEY")
    if not key:
        return []
    out: list[dict] = []
    with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
        filings = _list_ipo_filings(client, key, today)

        filings.sort(key=lambda it: it.get("rcept_dt", ""), reverse=True)
        for it in filings[:max_docs]:
            try:
                final = "발행조건확정" in it.get("report_nm", "")
                fields = parse_doc(_fetch_doc(client, key, it.get("rcept_no", "")), today, final=final)
            except Exception:
                continue
            if not fields:
                continue
            s, e = fields["subscr"]
            out.append(
                build_record(
                    name=it.get("corp_name", ""),
                    start=s,
                    end=e,
                    source="dart",
                    price=fields.get("price"),
                    band=fields["band"],
                    pay=fields["pay"],
                    refund=fields["pay"],
                    lead=fields["lead"],
                    shares=fields["shares"],
                    list_d=None,
                )
            )
    out.sort(key=lambda r: (r["subscr_start"], r["name"]))
    return out


SOURCES: list[tuple[str, "callable"]] = [
    ("dart", fetch_dart),
]


# Drop expired or incomplete subscription windows.
def _sane(records: list[dict], today: date) -> list[dict]:
    """청약일이 파싱됐고 마감 전인 레코드만."""
    return [
        r for r in records if r.get("subscr_start") and r.get("subscr_end") and r["subscr_end"] >= today
    ]


def fetch_upcoming(today: date, max_details: int = MAX_DOCS) -> list[dict]:
    """예정(마감 전) 공모주 청약 레코드. 소스 실패 시 [](비치명)."""
    for _sid, fn in SOURCES:
        try:
            good = _sane(fn(today, max_details), today)
        except Exception:
            continue
        if good:
            good.sort(key=lambda r: (r["subscr_start"], r["name"]))
            return good[:max_details]
    return []
