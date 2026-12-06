"""품목별 조사 시즌 창 — "비시즌이라 없는 것"과 "수집이 고장난 것"을 구분한다.

stale(31일+) 품목을 전부 회색으로 메인 목록에 깔아두면 사이트가 고장난 것처럼
보인다. 하지만 참외·복숭아처럼 철이 지나 조사가 끊긴 건 정상이다. 둘을 가르는
기준이 없으면 "숨겨도 되는 것"을 판단할 수 없다.

**왜 데이터로 추론하지 않는가**: price_history가 2026-03-31부터라 한 해 주기를
한 번도 못 봤다. "조사 안 됨"과 "우리 데이터 시작 전"을 구분할 수 없어서, 월별
데이터 유무로 시즌을 추론하면 봄 품목이 전부 비시즌으로 잡힌다.

그래서 기존 `season_service.SEASON_CALENDAR`처럼 명시 테이블로 둔다. 값은
① 우리가 실제로 관측한 조사 월 ② 품목별 출하기 — 둘을 함께 본 잠정값이다.
**1년치 데이터가 쌓이면 관측값으로 교정해야 한다.**

엔트리가 없는 품목은 연중 조사 품목으로 본다 → 비시즌으로 판정하지 않는다.
모르는 품목을 숨기는 쪽이 보여주는 쪽보다 위험하기 때문이다(수집 고장을
비시즌으로 오인해 조용히 감추는 사고를 막는다).
"""

from app.services.freshness import today_kst


# code → 조사가 이뤄지는 월(1~12). 주석의 "관측"은 2026-03-31 이후 실제 수집된 월.
ITEM_SEASON_MONTHS: dict[str, frozenset[int]] = {
    # 과일 — 여름·가을 단기 품목
    "korean_melon": frozenset({4, 5, 6, 7, 8, 9}),      # 참외: 관측 4·8·9
    "peach": frozenset({6, 7, 8, 9}),                    # 복숭아: 관측 8·9
    "grape_campbell": frozenset({8, 9, 10, 11}),         # 포도(캠벨): 관측 10·11
    # 사과 — 후지와 홍로가 상보적이다. 실측(2026): 후지 1~8월·11~12월 매일,
    # 9월 0일·10월 4일 / 홍로 8~12월, 1~7월 전무. 둘 다 그룹 "apple"의 형제라
    # 하나가 접혀도 그룹 카드는 남는다.
    "apple": frozenset({1, 2, 3, 4, 5, 6, 7, 8, 11, 12}),   # 후지: 9~10월 공백
    "apple_hongro": frozenset({8, 9, 10, 11, 12}),           # 홍로: 1~7월 전무
    # 채소 — 품종이 계절로 갈리는 것들
    "cabbage_spring": frozenset({5, 6, 7}),              # 배추(봄): 관측 6·7
    "radish_spring": frozenset({6, 7, 8}),               # 무(봄): 관측 7·8
    "cabbage": frozenset({1, 2, 3, 4, 5}),               # 배추(월동): 관측 3·4·5, 수확 1~3월
    "radish": frozenset({1, 2, 3, 4, 5, 6}),             # 무(월동): 관측 3·4·5·6
}


def is_off_season(code: str, month: int | None = None) -> bool:
    """지금이 이 품목의 조사 시즌 밖인가.

    엔트리가 없으면 항상 False — 연중 품목이거나 우리가 모르는 품목이다.
    """
    window = ITEM_SEASON_MONTHS.get(code)
    if window is None:
        return False
    return (month if month is not None else today_kst().month) not in window
