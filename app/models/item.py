from typing import TYPE_CHECKING

from sqlalchemy import Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:  # 런타임 순환 임포트 없이 전방 참조만 해결
    from app.models.price_history import PriceHistory


class Item(Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)

    # KAMIS API 매핑 정보
    kamis_category_code: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    kamis_item_code: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    kamis_kind_code: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    kamis_rank: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # 공공데이터포털 yy1_bfr_prc — 작년 같은 날 가격 (매일 수집 시 갱신).
    # 이름은 "avg"지만 평균이 아니라 단일 시점 값이다 (평년 필드는 API에 없음).
    avg_year_price: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)

    # 동일 품목 내 변형(부위·품종·용량) 그룹핑
    group_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    variant_label: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 쿠팡 파트너스 수동 등록 URL (없으면 검색 URL 폴백)
    coupang_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    price_history: Mapped[list["PriceHistory"]] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )
