from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CollectionRun(Base):
    """가격 수집 시도 기록.

    왜 필요한가: 기존에는 "수집이 돌았는가"를 price_history의 최신 날짜로
    추정했는데, 공공데이터 공표가 늦으면 수집이 정상이어도 새 날짜가 안 생긴다.
    그래서 '공표 지연'과 '수집기 고장'을 구분할 수 없었고, 2026-09·12월 두 번의
    장애가 모두 무성 실패로 지나갔다. 시도 자체를 남겨 이 둘을 가른다.
    """

    __tablename__ = "collection_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # schedule | startup | watchdog | selfheal | admin | backfill
    trigger: Mapped[str] = mapped_column(String(20), nullable=False, default="schedule")
    national_saved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    regional_saved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # "마지막 성공 수집" 조회가 가장 빈번 (헬스체크·워치독·자가치유)
        Index("ix_collection_run_ok_started", "ok", "started_at"),
    )
