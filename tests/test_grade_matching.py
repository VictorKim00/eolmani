"""품종·등급 매칭 테스트.

예전에는 품종이 안 맞으면 "등급만 일치"로 폴백했다. 조사 품종이 계절마다 바뀌는
KAMIS 특성상, 그 폴백이 다른 품종 가격을 원래 이름으로 저장했다. 2026-12-04
전수 조사에서 10개 품목이 오염된 상태였다 — "포도(캠벨)"에 샤인머스켓 가격,
"배추(월동)"에 가을배추 가격, "방울토마토"에 대추방울토마토 가격.
"""

import pytest

from app.services.kamis_client import find_grade_row, unit_matches


def row(vrty: str, grade: str, price: str = "1000") -> dict:
    return {"vrty_cd": vrty, "vrty_nm": f"품종{vrty}", "grd_nm": grade, "exmn_dd_prc": price}


def test_exact_variety_and_grade_match() -> None:
    rows = [row("01", "중품"), row("03", "상품"), row("03", "중품")]
    assert find_grade_row(rows, "상품", "03") is rows[1]


def test_wrong_variety_is_skipped_not_substituted() -> None:
    """캠벨(01)을 요청했는데 샤인머스켓(12)만 있으면 결측이어야 한다."""
    rows = [row("12", "L과", "11000")]
    assert find_grade_row(rows, "L과", "01") is None


def test_right_variety_wrong_grade_is_skipped() -> None:
    """같은 품종이라도 등급이 다르면 다른 가격이다."""
    rows = [row("03", "중품")]
    assert find_grade_row(rows, "상품", "03") is None


def test_variety_filter_applies_even_without_rank() -> None:
    """등급을 지정하지 않는 품목(김)도 품종은 지켜야 한다.

    예전에는 rank가 없으면 rows[0]을 그대로 썼다 — 마른김을 요청해도 응답
    첫 줄이 구운김이면 구운김 가격이 저장됐다.
    """
    rows = [row("01", "-", "2000"), row("00", "-", "1400")]
    picked = find_grade_row(rows, None, "00")
    assert picked is not None and picked["vrty_cd"] == "00"


def test_no_variety_configured_falls_back_to_grade_only() -> None:
    """품종을 지정하지 않은 품목은 등급만으로 고른다."""
    rows = [row("01", "중품"), row("02", "상품")]
    assert find_grade_row(rows, "상품", None) is rows[1]


def test_empty_rows() -> None:
    assert find_grade_row([], "상품", "01") is None


def test_no_rank_and_no_kind_takes_first() -> None:
    rows = [row("01", "-"), row("02", "-")]
    assert find_grade_row(rows, None, None) is rows[0]


# ── 조사 단위 변경 가드 ───────────────────────────────────────────


def urow(vrty: str, grade: str, unit: str, size, price: str = "1000") -> dict:
    return {"vrty_cd": vrty, "vrty_nm": f"품종{vrty}", "grd_nm": grade,
            "unit": unit, "unit_sz": size, "exmn_dd_prc": price}


@pytest.mark.parametrize(
    ("expected", "unit", "size", "ok"),
    [
        ("50g", "g", "50", True),
        ("50g", "g", 50, True),        # 숫자로 와도 같다
        ("50g", "g", "100", False),    # 깻잎이 겪은 실제 변경
        ("1kg", "kg", "1", True),
        ("10개", "개", "10", True),
        ("10개", "개", "1", False),
        ("30구", "구", "30", True),
        ("1포기", "포기", "1", True),
        ("", "g", "50", True),         # 기대 단위 미지정이면 검사 안 함
        ("1kg", "kg", None, True),     # 응답에 단위 정보가 없으면 판단 보류
    ],
)
def test_unit_matches(expected: str, unit: str, size, ok: bool) -> None:
    assert unit_matches(urow("00", "상품", unit, size), expected) is ok


def test_unit_change_is_skipped_not_mixed() -> None:
    """단위가 바뀌면 다른 숫자다 — 이어 붙이면 가격이 절반으로 꺾인다.

    깻잎이 2026-07 중순에 100g→50g으로 바뀌었고, 차트에 -50% 계단이 남았다.
    """
    rows = [urow("00", "상품", "g", "100", "2290")]
    assert find_grade_row(rows, "상품", "00", "perilla", "50g") is None


def test_matching_unit_is_accepted() -> None:
    rows = [urow("00", "상품", "g", "50", "1147")]
    picked = find_grade_row(rows, "상품", "00", "perilla", "50g")
    assert picked is not None and picked["exmn_dd_prc"] == "1147"


def test_unit_check_picks_the_right_row_among_several() -> None:
    """전환기에는 두 단위가 같이 내려왔다 — 우리 단위와 같은 쪽을 골라야 한다."""
    rows = [urow("00", "상품", "g", "100", "2290"), urow("00", "상품", "g", "50", "1147")]
    picked = find_grade_row(rows, "상품", "00", "perilla", "50g")
    assert picked["exmn_dd_prc"] == "1147"
