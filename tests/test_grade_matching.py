"""품종·등급 매칭 테스트.

예전에는 품종이 안 맞으면 "등급만 일치"로 폴백했다. 조사 품종이 계절마다 바뀌는
KAMIS 특성상, 그 폴백이 다른 품종 가격을 원래 이름으로 저장했다. 2026-12-04
전수 조사에서 10개 품목이 오염된 상태였다 — "포도(캠벨)"에 샤인머스켓 가격,
"배추(월동)"에 가을배추 가격, "방울토마토"에 대추방울토마토 가격.
"""

from app.services.kamis_client import find_grade_row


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
