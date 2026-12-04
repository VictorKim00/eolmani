"""월별 추천 picks가 요청 간에 공유되지 않는지 검사.

picks는 모듈 상수 SEASON_CALENDAR에서 나오는데, 홈 렌더가 각 pick에
signal·price·unit을 덧쓴다. 원본을 그대로 주면 상수가 오염돼 다른 지역·다른
방문자의 가격이 그대로 보인다(실제로 제주 → 의정부 순서로 열면 갈치 데이터가
없는 의정부에 제주 가격 15,000원이 노출됐다).
"""

from app.services.season_service import SEASON_CALENDAR, get_this_month_season


def test_picks_are_not_shared_between_calls() -> None:
    first = get_this_month_season()
    second = get_this_month_season()
    assert first["picks"] is not second["picks"]
    if first["picks"]:
        assert first["picks"][0] is not second["picks"][0]


def test_mutation_does_not_leak_to_module_constant() -> None:
    season = get_this_month_season()
    if not season["picks"]:
        return
    season["picks"][0]["price"] = 99999
    season["picks"][0]["signal"] = "green"

    again = get_this_month_season()
    assert again["picks"][0].get("price") is None
    assert again["picks"][0].get("signal") is None
    assert SEASON_CALENDAR[season["month"]][0].get("price") is None


def test_calendar_entries_keep_their_defining_fields() -> None:
    """복사본이어도 원본의 필드는 그대로여야 한다."""
    season = get_this_month_season()
    for pick in season["picks"]:
        assert pick["name"]
        assert pick["reason"]
        assert "item_code" in pick
