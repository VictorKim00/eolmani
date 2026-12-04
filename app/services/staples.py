"""
'자주 사는 품목' 목록.

타겟 사용자(주 1회 이상 직접 장을 보는 1~2인 가구·가족 장보기 담당자)가
반복해서 사는 품목. 홈 히어로 선정에 가산점을 주고, 장바구니가 비었을 때
추천 칩으로도 쓸 예정이다(Sprint 2).

실제 DB의 item code로 검증한 목록 — 계획서에 있던 '우유'는 추적 품목이 아니라 제외.
"""

STAPLE_ITEMS: frozenset[str] = frozenset({
    "egg_30",       # 계란
    "onion",        # 양파
    "green_onion",  # 대파
    "pork_belly",   # 돼지 삼겹살
    "tomato",       # 토마토
    "apple",        # 사과
    "mackerel",     # 고등어
    "cabbage",      # 배추(월동)
    "potato",       # 감자
})

# 자주 사는 품목에 주는 가산점(%p). "10%p 덜 싸도 먼저 보여준다"는 뜻.
# 이 값만으로는 부족할 때를 대비해 pick_hero가 최소 한 칸을 따로 보장한다.
STAPLE_BONUS_PCT = 10.0
