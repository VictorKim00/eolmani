"""
품종 오염 행 정리 (2026-12-04 1회성).

배경: find_grade_row가 품종 불일치 시 "등급만 일치"로 폴백하던 시절, 조사 품종이
계절에 따라 바뀌면 다른 품종 가격이 원래 품목 이름으로 저장됐다. 예를 들어
서울의 "배추(월동)"·"배추(봄)"·"배추(가을)"이 모두 3,550원으로 같았는데,
셋 다 실제로는 가을배추 가격이었다.

커밋 2123366에서 매칭을 엄격하게 바꿔 **새로운 오염은 멈췄지만**, 이미 저장된
행은 남아 있다. 그 행들은 날짜가 최신이라 '오래된 가격' 경고에도 걸리지 않고,
비시즌 품목의 마지막 가격으로 계속 남는다. 그래서 지워야 한다.

지우는 범위: 아래 품목의 **지역 행 중 기준일 이후** 것만.
  기준일 = 전국 평균의 마지막 조사일. 전국 평균은 최근일자 API에서 품종별로
  내려오므로 폴백에 오염되지 않았고, 그 날짜가 해당 품종이 실제로 조사된
  마지막 날이다. 그 이후의 지역 행은 전부 다른 품종에서 온 것이다.

전국 평균 행은 건드리지 않는다. 아래 목록에 없는 품목도 건드리지 않는다
(감자·감귤·방울토마토·오징어는 새 매핑이 저장돼 있던 품종과 일치해 그대로 유효,
오이(취청)·느타리버섯은 전국 조사가 살아 있어 지역별 결측이 31일 내 자연 해소).

두 번째 정리 대상 — 조사 단위 변경:
  깻잎은 2026-07 중순에 KAMIS 조사 단위가 100g → 50g으로 바뀌었다. 우리는 그걸
  모른 채 같은 품목에 이어 붙여서 차트에 -50% 계단이 생겼다
  (7/14 1,900원 → 7/15 951원). 단위가 다르면 다른 숫자라 이어 붙일 수 없다.
  전환기(6/26~7/14)에는 두 단위가 번갈아 들어와 일괄 환산도 못 한다.
  → 2026-07-15 **이전** 행을 지워 50g 기준으로만 남긴다.
  (커밋 이후로는 unit_matches 가드가 같은 일을 막는다)

실행:
    python scripts/cleanup_contaminated.py          # 미리보기(기본)
    python scripts/cleanup_contaminated.py --apply  # 실제 삭제
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import text

from app.database import SessionLocal

# (품목 코드, 해당 품종이 마지막으로 실제 조사된 날 = 이 날 이후 지역 행은 오염)
TARGETS: list[tuple[str, date]] = [
    ("cabbage",        date(2026, 5, 18)),   # 월동배추 → 이후 가을배추가 저장됨
    ("cabbage_spring", date(2026, 7, 23)),   # 봄배추   → 이후 가을배추
    ("radish",         date(2026, 6, 12)),   # 월동무   → 이후 가을무
    ("radish_spring",  date(2026, 8, 4)),    # 봄무     → 이후 가을무
    ("grape_campbell", date(2026, 11, 5)),   # 캠벨얼리 → 이후 샤인머스켓
]

# (품목 코드, 이 날짜 **이전** 행을 삭제) — 조사 단위가 바뀐 품목
UNIT_CHANGE_TARGETS: list[tuple[str, date]] = [
    ("perilla", date(2026, 7, 15)),  # 100g → 50g
]

_COUNT_SQL = text("""
    SELECT count(*), min(ph.recorded_date), max(ph.recorded_date),
           count(DISTINCT ph.region_code)
    FROM price_history ph JOIN items i ON i.id = ph.item_id
    WHERE i.code = :code AND ph.region_code <> '' AND ph.recorded_date > :cutoff
""")

_DELETE_SQL = text("""
    DELETE FROM price_history ph USING items i
    WHERE i.id = ph.item_id AND i.code = :code
      AND ph.region_code <> '' AND ph.recorded_date > :cutoff
""")


_UNIT_COUNT_SQL = text("""
    SELECT count(*), min(ph.recorded_date), max(ph.recorded_date)
    FROM price_history ph JOIN items i ON i.id = ph.item_id
    WHERE i.code = :code AND ph.recorded_date < :cutoff
""")

_UNIT_DELETE_SQL = text("""
    DELETE FROM price_history ph USING items i
    WHERE i.id = ph.item_id AND i.code = :code AND ph.recorded_date < :cutoff
""")


def main(apply: bool) -> int:
    db = SessionLocal()
    total = 0
    try:
        print("1) 품종 오염 — 지역 행 중 기준일 이후 (전국 평균 행은 유지)\n")
        for code, cutoff in TARGETS:
            n, dmin, dmax, regions = db.execute(
                _COUNT_SQL, {"code": code, "cutoff": cutoff}
            ).one()
            total += n or 0
            span = f"{dmin} ~ {dmax}" if n else "-"
            print(f"  {code:16s} 기준일 {cutoff}  삭제대상 {n:6,d}행  {span}  지역 {regions}곳")
            if apply and n:
                db.execute(_DELETE_SQL, {"code": code, "cutoff": cutoff})

        print("\n2) 조사 단위 변경 — 기준일 **이전** 행 전체 (전국·지역 모두)\n")
        for code, cutoff in UNIT_CHANGE_TARGETS:
            n, dmin, dmax = db.execute(
                _UNIT_COUNT_SQL, {"code": code, "cutoff": cutoff}
            ).one()
            total += n or 0
            span = f"{dmin} ~ {dmax}" if n else "-"
            print(f"  {code:16s} 기준일 {cutoff}  삭제대상 {n:6,d}행  {span}")
            if apply and n:
                db.execute(_UNIT_DELETE_SQL, {"code": code, "cutoff": cutoff})

        print(f"\n  합계 {total:,}행")
        if apply:
            db.commit()
            print("  → 삭제 완료 (커밋됨)")
        else:
            print("  → 미리보기입니다. 실제로 지우려면 --apply 를 붙이세요.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(apply="--apply" in sys.argv))
