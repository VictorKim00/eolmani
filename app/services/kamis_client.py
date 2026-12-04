"""
공공데이터포털(data.go.kr) 농산물 가격 API 클라이언트.

APIs (KAMIS 데이터, WAF 우회):
  - 최근일자: GET https://apis.data.go.kr/B552845/recent/price
    → 전국 평균 최신가격 + 1일전/1주전/1개월전 기준가
  - 기간별:   GET https://apis.data.go.kr/B552845/perDay/price
    → 날짜 범위 + 지역(sgg_cd)별 소매가격
"""

import logging
import re
from collections import defaultdict

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_RECENT_URL = "https://apis.data.go.kr/B552845/recent/price"
_PER_DAY_URL = "https://apis.data.go.kr/B552845/perDay/price"

# data.go.kr는 numOfRows를 최대 1000으로 캡한다. 그 이상은 pageNo로 순회해야 한다.
_MAX_ROWS_PER_PAGE = 1000
_MAX_PAGES = 50  # 안전장치 (품목·기간당 5만건이면 충분)


def _parse_price(value: str | None) -> float | None:
    if not value:
        return None
    cleaned = value.replace(",", "").strip()
    if not cleaned or cleaned == "-":
        return None
    try:
        v = float(cleaned)
        return v if v > 0 else None
    except ValueError:
        return None


def _extract_items(data: dict) -> list[dict]:
    items = data.get("response", {}).get("body", {}).get("items", {})
    if not items:
        return []
    item = items.get("item", [])
    return [item] if isinstance(item, dict) else (item or [])


def _total_count(data: dict) -> int:
    try:
        return int(data.get("response", {}).get("body", {}).get("totalCount", 0))
    except (TypeError, ValueError):
        return 0


async def fetch_recent(
    category_code: str,
    item_code: str,
    kind_code: str | None = None,  # 참고용, 필터에는 사용하지 않음 (계절별 품종 변동)
) -> list[dict]:
    """최근일자 API: 전국 평균 최신가격 조회 (날짜 지정 불필요)."""
    if not settings.data_go_kr_key:
        logger.warning("DATA_GO_KR_KEY 미설정 — 수집 건너뜀")
        return []

    params: dict = {
        "serviceKey": settings.data_go_kr_key,
        "returnType": "json",
        "pageNo": "1",
        "numOfRows": "100",
        "cond[se_cd::EQ]": "01",
        "cond[ctgry_cd::EQ]": category_code,
        "cond[item_cd::EQ]": item_code,
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(_RECENT_URL, params=params)
        if not resp.is_success:
            logger.warning(f"[최근일자] HTTP {resp.status_code} item={item_code}")
            resp.raise_for_status()
        data = resp.json()

    rows = _extract_items(data)
    logger.debug(f"[최근일자] item={item_code} → {len(rows)}건")
    return rows


async def fetch_per_day(
    category_code: str,
    item_code: str,
    date_from: str,  # YYYYMMDD
    date_to: str,    # YYYYMMDD
    kind_code: str | None = None,  # 참고용, 필터에는 사용하지 않음 (계절별 품종 변동)
    region_code: str | None = None,
) -> list[dict]:
    """기간별 소매가격 API. region_code 미지정 시 전 지역 반환."""
    if not settings.data_go_kr_key:
        return []

    base_params: dict = {
        "serviceKey": settings.data_go_kr_key,
        "returnType": "json",
        "numOfRows": str(_MAX_ROWS_PER_PAGE),
        "cond[exmn_ymd::GTE]": date_from,
        "cond[exmn_ymd::LTE]": date_to,
        "cond[se_cd::EQ]": "01",
        "cond[ctgry_cd::EQ]": category_code,
        "cond[item_cd::EQ]": item_code,
    }
    if region_code:
        base_params["cond[sgg_cd::EQ]"] = region_code

    rows: list[dict] = []
    async with httpx.AsyncClient(timeout=20.0) as client:
        for page in range(1, _MAX_PAGES + 1):
            resp = await client.get(_PER_DAY_URL, params={**base_params, "pageNo": str(page)})
            if not resp.is_success:
                logger.warning(f"[기간별] HTTP {resp.status_code} item={item_code} page={page}")
                resp.raise_for_status()
            data = resp.json()
            page_rows = _extract_items(data)
            rows.extend(page_rows)
            total = _total_count(data)
            if len(rows) >= total or len(page_rows) < _MAX_ROWS_PER_PAGE:
                break
        else:
            logger.warning(f"[기간별] item={item_code} {date_from}~{date_to} — {_MAX_PAGES}페이지 초과, 잘림")

    logger.debug(f"[기간별] item={item_code} {date_from}~{date_to} → {len(rows)}건")
    return rows


_UNIT_RE = re.compile(r"(\d+)\s*([^\d\s]+)")


def unit_matches(row: dict, expected_unit: str) -> bool:
    """응답의 조사 단위가 우리가 표시하는 단위와 같은지.

    KAMIS는 조사 단위를 바꾸기도 한다 — 깻잎은 2026-07 중순에 100g→50g으로
    바뀌었고, 우리는 그걸 모른 채 같은 품목에 이어 붙여서 가격이 절반으로
    꺾이는 계단이 생겼다(7/14 1,900원 → 7/15 951원). 단위가 다르면 다른
    숫자이므로 섞으면 안 된다.

    expected_unit이 비었거나 형식을 못 읽으면 검사하지 않는다.
    """
    m = _UNIT_RE.fullmatch(expected_unit.strip()) if expected_unit else None
    if m is None:
        return True
    want_size, want_unit = int(m.group(1)), m.group(2)
    try:
        got_size = int(row.get("unit_sz"))
    except (TypeError, ValueError):
        return True  # 응답에 단위 정보가 없으면 판단하지 않는다
    return got_size == want_size and row.get("unit") == want_unit


def find_grade_row(
    rows: list[dict],
    kamis_rank: str | None,
    kind_code: str | None = None,
    item_code: str = "",
    expected_unit: str = "",
) -> dict | None:
    """
    품종(vrty_cd) + 등급(grd_nm)이 모두 일치하는 row 선택. 없으면 None.

    **품종이 지정돼 있으면 반드시 그 품종이어야 한다.** 예전에는 품종이 안 맞으면
    "등급만 일치"로 폴백했는데, 그 결과 조사 품종이 계절에 따라 바뀔 때마다 다른
    품종 가격이 원래 이름으로 저장됐다. 실제로 10개 품목이 오염돼 있었다 —
    "포도(캠벨)"에 샤인머스켓 가격, "배추(월동)"에 가을배추 가격, "방울토마토"에
    대추방울토마토 가격이 들어갔다. 제철이 아니어서 데이터가 없는 건 freshness가
    "오래된 가격"으로 정직하게 알려주므로, 결측이 오염보다 낫다.
    """
    if not rows:
        return None

    candidates = rows
    if kind_code:
        candidates = [r for r in rows if r.get("vrty_cd") == kind_code]
        if not candidates:
            varieties = sorted({(r.get("vrty_cd"), r.get("vrty_nm")) for r in rows})
            # 지역마다 조사 품종이 달라 정상 운영에서도 자주 발생한다(수백 건).
            # 건건이 WARNING으로 남기면 진짜 오류가 묻히므로 DEBUG로 두고,
            # 수집이 끝날 때 품목별 집계만 요약한다.
            logger.debug(
                f"[품종 없음] item={item_code or '?'} kind={kind_code!r} — "
                f"응답 품종={varieties} — 이 건 건너뜀"
            )
            return None

    if kamis_rank:
        candidates = [r for r in candidates if r.get("grd_nm") == kamis_rank]
        if not candidates:
            grades = sorted({r.get("grd_nm") for r in rows if not kind_code or r.get("vrty_cd") == kind_code})
            logger.debug(
                f"[등급 없음] item={item_code or '?'} kind={kind_code!r} rank={kamis_rank!r} — "
                f"해당 품종의 응답 등급={grades} — 이 건 건너뜀"
            )
            return None

    for row in candidates:
        if unit_matches(row, expected_unit):
            return row

    sizes = sorted({f"{r.get('unit_sz')}{r.get('unit')}" for r in candidates})
    logger.warning(
        f"[단위 변경 감지] item={item_code or '?'} 표시단위={expected_unit!r} — "
        f"응답 단위={sizes} — 이 건 건너뜀 (품목 단위 표기를 갱신해야 합니다)"
    )
    return None




def group_by_region(rows: list[dict]) -> dict[str, list[dict]]:
    """기간별 API 결과를 sgg_cd 별로 그루핑."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        sgg_cd = row.get("sgg_cd", "")
        groups[sgg_cd].append(row)
    return dict(groups)
