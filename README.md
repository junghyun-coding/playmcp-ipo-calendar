<img src="assets/icon.svg" width="62" align="right" alt="">

# 따상 · 공모주 청약 캘린더

[![Tests](https://github.com/junghyun-coding/playmcp-ipo-calendar/actions/workflows/tests.yml/badge.svg)](https://github.com/junghyun-coding/playmcp-ipo-calendar/actions/workflows/tests.yml) &nbsp; `Python 3.12` `FastMCP` `HTTPX` `Starlette`

국내 공모주와 실권주의 청약 일정을 묻고, 종목별 공모가와 환불일을 확인하는 카카오 PlayMCP 서버입니다.

> 이번 주 청약 중인 종목이랑 앞으로 2주 동안 청약할 종목을 보여줘.

[OpenDART 공시](forward.py)에서 희망공모가와 예정일을 읽고, [한국투자증권 일정](data.py)과 합칩니다. 종목이 겹치면 한국투자증권 정보를 우선하고 희망 가격과 확정 가격을 구분합니다.

## 사용 가능한 도구

| 기능 | [도구 이름](server.py) |
| --- | --- |
| 이번 주 · 기간별 청약 | `this_week_ipos` · `upcoming_ipos` |
| 종목 상세 · 실권주 | `ipo_detail` · `forfeit_schedule` |
| 청약 시작일과 메모 | `save_to_calendar` |

`save_to_calendar`는 캘린더에 옮길 텍스트만 만듭니다. 일정 등록은 사용자가 직접 합니다.

## 로컬 실행

Python 3.12 가상 환경에서 의존성을 설치합니다. 아래 테스트는 API 키 없이 정정 공시의 날짜 처리, 가격 구분, 데이터 소스별 장애와 응답 크기 제한을 확인합니다.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -v
```

[.env.example](.env.example)을 `.env`로 복사한 뒤 한국투자증권의 `KIS_APP_KEY`, `KIS_APP_SECRET`을 입력합니다. 예정 공시까지 조회하려면 `OPENDART_KEY`도 입력합니다. 발급받은 토큰은 로컬 `.kis_token.json`에 캐시됩니다.

```sh
python server.py
```

MCP 클라이언트에서 Streamable HTTP로 `http://127.0.0.1:8080/mcp`에 연결합니다. `GET /health`는 서버가 실행 중인지 확인합니다.

<details>
<summary>Docker로 실행하기</summary>

```sh
docker build -t playmcp-ipo-calendar .
docker run --rm --env-file .env -p 127.0.0.1:8080:8080 playmcp-ipo-calendar
```

</details>
