"""품종 점유율 가드 — 우리 품종이 비주력으로 밀려난 걸 잡는지 검사.

2026-09에 사과를 후지→홍로로 바꾼 뒤 12월까지 홍로 가격이 "사과"로 나갔다.
기존 `_find_mapping_drift`는 데이터가 아예 없을 때만 잡아서 이 경우를 놓쳤다.
"""

from app.models.item import Item
from app.scheduler.price_collector import (
    _VARIETY_SHARE_FLOOR,
    _find_variety_drift,
    _variety_share,
)


def row(vrty_cd: str, ymd: str = "20261203", vrty_nm: str = "") -> dict:
    return {"vrty_cd": vrty_cd, "vrty_nm": vrty_nm or f"품종{vrty_cd}", "exmn_ymd": ymd}


def item(code: str, kind: str, group: str | None = None) -> Item:
    return Item(
        code=code, name=code, category="과일", unit="10개",
        kamis_category_code="400", kamis_item_code="411",
        kamis_kind_code=kind, kamis_rank="상품", group_code=group,
    )


# ── _variety_share ────────────────────────────────────────────────

def test_share_counts_only_newest_date() -> None:
    """옛 날짜에만 있던 품종이 점유율을 부풀리면 안 된다."""
    rows = [row("05") for _ in range(8)] + [row("07", "20261101") for _ in range(50)]
    mine, top_nm, top_pct = _variety_share(rows, "05")
    assert mine == 100.0
    assert top_pct == 100.0


def test_share_of_minority_variety() -> None:
    # 사과 실측: 후지 78 / 시나노 58 / 홍로 10
    rows = [row("05", vrty_nm="후지") for _ in range(78)]
    rows += [row("08", vrty_nm="시나노골드") for _ in range(58)]
    rows += [row("07", vrty_nm="홍로") for _ in range(10)]
    mine, top_nm, top_pct = _variety_share(rows, "07")
    assert round(mine, 1) == 6.8
    assert top_nm == "후지"
    assert round(top_pct, 1) == 53.4


def test_share_returns_none_without_rows() -> None:
    assert _variety_share([], "05") is None


# ── _find_variety_drift ───────────────────────────────────────────

def test_minority_single_item_is_flagged() -> None:
    items = [item("apple", "07")]
    share = {"apple": (6.8, "후지", 53.4)}
    flagged = _find_variety_drift(items, share)
    assert len(flagged) == 1
    assert flagged[0].startswith("apple(")
    assert "후지" in flagged[0]


def test_dominant_single_item_is_not_flagged() -> None:
    items = [item("pear", "01")]
    assert _find_variety_drift(items, {"pear": (100.0, "신고", 100.0)}) == []


def test_lowest_normal_observed_share_passes() -> None:
    """실측 정상 최저(오이 51.6%)가 통과해야 임계값이 안전하다."""
    items = [item("cucumber", "01")]
    assert _find_variety_drift(items, {"cucumber": (51.6, "다다기계통", 51.6)}) == []
    assert _VARIETY_SHARE_FLOOR < 51.6


def test_group_with_one_healthy_sibling_is_not_flagged() -> None:
    """배추: 월동·봄이 비시즌이어도 가을이 주력이면 정상이다."""
    items = [
        item("cabbage_fall", "01", group="cabbage"),
        item("cabbage", "02", group="cabbage"),
        item("cabbage_spring", "03", group="cabbage"),
    ]
    share = {"cabbage_fall": (100.0, "가을", 100.0), "cabbage": (0.0, "가을", 100.0),
             "cabbage_spring": (0.0, "가을", 100.0)}
    assert _find_variety_drift(items, share) == []


def test_group_with_no_healthy_sibling_is_flagged() -> None:
    items = [
        item("apple_fuji", "05", group="apple"),
        item("apple_hongro", "07", group="apple"),
    ]
    share = {"apple_fuji": (4.0, "시나노골드", 90.0), "apple_hongro": (6.0, "시나노골드", 90.0)}
    flagged = _find_variety_drift(items, share)
    assert flagged == ["apple(그룹 전체가 비주력)"]


def test_fragmented_item_is_not_flagged() -> None:
    """풋고추: 품종이 애초에 4등분이라 20% 아래여도 정상이다 (실측 오탐 사례).

    꽈리 26.9 / 청양 26.9 / 오이맛 26.3 / 녹광 19.9 — 우리가 녹광을 쥔 게 맞다.
    절대 점유율만 보면 걸리므로 1위와의 배수를 함께 본다.
    """
    items = [item("green_pepper", "00", group=None)]
    assert _find_variety_drift(items, {"green_pepper": (19.9, "꽈리고추", 26.9)}) == []


def test_vanished_variety_is_flagged() -> None:
    """우리 품종이 아예 조사되지 않으면(0%) 반드시 걸려야 한다."""
    items = [item("x", "99")]
    assert len(_find_variety_drift(items, {"x": (0.0, "다른품종", 100.0)})) == 1


def test_item_without_share_data_is_ignored() -> None:
    """축산처럼 기간별 API에 품종 행이 없는 품목은 판단하지 않는다."""
    assert _find_variety_drift([item("egg_30", "01")], {}) == []
