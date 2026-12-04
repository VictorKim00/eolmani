"""조사 품종·등급·단위 변경 자동 감지 테스트.

KAMIS는 계절마다 조사 품종을 바꾼다(배추 봄→여름→가을→월동). 2026-12-04에
그 변화를 3개월 넘게 못 따라가 10개 품목이 다른 품종 가격을 보여주고 있었다.
이제 매칭이 엄격해 조용히 틀리지는 않지만, 바뀌었다는 걸 사람이 알아야 한다.
"""

from collections import Counter
from types import SimpleNamespace

from app.scheduler.price_collector import _find_mapping_drift


def item(code: str, group: str | None = None):
    return SimpleNamespace(code=code, group_code=group)


def test_single_item_with_api_data_but_no_saves_is_flagged() -> None:
    """토마토처럼 그룹 없는 품목은 바로 걸린다."""
    items = [item("tomato")]
    flagged = _find_mapping_drift(items, Counter({"tomato": 120}), Counter())
    assert flagged == ["tomato"]


def test_item_saving_normally_is_not_flagged() -> None:
    items = [item("tomato")]
    assert _find_mapping_drift(items, Counter({"tomato": 120}), Counter({"tomato": 20})) == []


def test_out_of_season_item_is_not_flagged() -> None:
    """제철이 끝나 기간별 API에 아무것도 없으면 정상이다(복숭아·참외)."""
    items = [item("peach")]
    assert _find_mapping_drift(items, Counter(), Counter()) == []


def test_group_is_judged_as_a_whole() -> None:
    """배추는 계절마다 품종이 번갈아 조사된다.

    월동배추가 지금 비는 건 정상 — 같은 그룹의 가을배추가 받고 있으면 문제없다.
    """
    items = [item("cabbage", "cabbage"), item("cabbage_fall", "cabbage")]
    api = Counter({"cabbage": 88, "cabbage_fall": 244})
    saved = Counter({"cabbage_fall": 244})
    assert _find_mapping_drift(items, api, saved) == []


def test_group_with_no_member_saving_is_flagged() -> None:
    """그룹 전체가 최근 데이터를 못 받으면 매핑이 어긋난 것이다."""
    items = [item("cabbage", "cabbage"), item("cabbage_fall", "cabbage")]
    api = Counter({"cabbage": 88, "cabbage_fall": 88})
    assert _find_mapping_drift(items, api, Counter()) == ["cabbage(그룹)"]


def test_mixed_singles_and_groups_are_sorted() -> None:
    items = [item("tomato"), item("radish", "radish"), item("radish_fall", "radish")]
    api = Counter({"tomato": 10, "radish": 10, "radish_fall": 10})
    flagged = _find_mapping_drift(items, api, Counter())
    assert flagged == ["radish(그룹)", "tomato"]
