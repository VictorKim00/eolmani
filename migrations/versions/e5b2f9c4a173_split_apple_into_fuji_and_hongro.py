"""사과를 후지/홍로 그룹으로 분리하고 홍로 구간 가격을 새 품목으로 옮긴다

Revision ID: e5b2f9c4a173
Revises: d1a7c3b8e5f2
Create Date: 2026-12-06

배경
----
`apple`은 2026-09-12(커밋 66539b0)에 후지(05)→홍로(07)로 매핑이 바뀌었다.
그때는 옳았다 — 9월엔 후지 조사가 0일이다. 하지만 11월부터 후지가 돌아왔는데
매핑은 그대로라, 12월까지 홍로 가격(22,458원)이 "사과"로 나갔다. 같은 날
후지는 18,202원이었다(KAMIS 대표값).

품종 하나로는 사과의 1년을 덮을 수 없다(실측: 후지 1~8월·11~12월, 9월 0일 /
홍로 8~12월, 1~7월 전무). 그래서 배추·무·포도처럼 그룹으로 쪼갠다.

이 마이그레이션이 하는 일
------------------------
1. `apple_hongro` 품목 생성 (없으면). 상세 값은 뒤이어 도는 seed_items.py가 확정한다
2. 2026-09-12 이후의 `apple` 가격 행을 `apple_hongro`로 **이동**
   — 지우지 않는다. 홍로 가격으로서는 유효한 데이터이고, 이름만 틀렸다
3. `apple`의 avg_year_price 초기화 — 홍로 기준으로 들어간 값이라 다음 수집이 후지로 다시 채운다

2026-09-12 이전 행은 그대로 둔다 — 그때 `apple`은 후지였다.
"""

import sqlalchemy as sa
from alembic import op

revision = "e5b2f9c4a173"
down_revision = "d1a7c3b8e5f2"
branch_labels = None
depends_on = None

# 매핑이 홍로로 바뀐 커밋(66539b0)의 날짜
_SWITCH_DATE = "2026-09-12"


def upgrade() -> None:
    conn = op.get_bind()

    apple_id = conn.execute(
        sa.text("SELECT id FROM items WHERE code = 'apple'")
    ).scalar()
    if apple_id is None:
        return  # 사과가 없는 DB(테스트 등)에서는 할 일이 없다

    hongro_id = conn.execute(
        sa.text("SELECT id FROM items WHERE code = 'apple_hongro'")
    ).scalar()
    if hongro_id is None:
        hongro_id = conn.execute(
            sa.text("""
                INSERT INTO items (code, name, category, unit, kamis_category_code,
                                   kamis_item_code, kamis_kind_code, kamis_rank,
                                   group_code, variant_label, sort_order)
                VALUES ('apple_hongro', '사과(홍로)', '과일', '10개', '400',
                        '411', '07', '상품', 'apple', '홍로', 1)
                RETURNING id
            """)
        ).scalar()

    moved = conn.execute(
        sa.text("""
            UPDATE price_history
               SET item_id = :hongro_id
             WHERE item_id = :apple_id
               AND recorded_date >= :switch_date
        """),
        {"hongro_id": hongro_id, "apple_id": apple_id, "switch_date": _SWITCH_DATE},
    ).rowcount
    print(f"[사과 분리] 홍로 구간 {moved}행을 apple_hongro로 이동")

    conn.execute(
        sa.text("UPDATE items SET avg_year_price = NULL WHERE id = :id"),
        {"id": apple_id},
    )


def downgrade() -> None:
    conn = op.get_bind()
    apple_id = conn.execute(sa.text("SELECT id FROM items WHERE code = 'apple'")).scalar()
    hongro_id = conn.execute(
        sa.text("SELECT id FROM items WHERE code = 'apple_hongro'")
    ).scalar()
    if apple_id is None or hongro_id is None:
        return

    conn.execute(
        sa.text("UPDATE price_history SET item_id = :apple_id WHERE item_id = :hongro_id"),
        {"apple_id": apple_id, "hongro_id": hongro_id},
    )
    conn.execute(sa.text("DELETE FROM items WHERE id = :id"), {"id": hongro_id})
