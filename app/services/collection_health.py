"""
수집 시도 기록과 데이터 헬스 요약.

`collection_run` 테이블에 수집 시도를 남기고, "마지막으로 성공한 수집이
언제인가"를 기준으로 정체 여부를 판단한다. price_history의 최신 날짜로
추정하면 공표 지연(정상)과 수집기 고장(장애)을 구분할 수 없다.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.collection_run import CollectionRun
from app.services.freshness import DELAYED_MAX_DAYS, FRESH_MAX_DAYS, KST, today_kst
from app.services.price_service import MIN_REGIONS_FOR_AVERAGE, REGIONAL_LOOKBACK_DAYS

logger = logging.getLogger(__name__)

# 06:00·15:00 하루 두 번 → 14시간 넘게 성공 기록이 없으면 최소 한 번은 놓친 것
STALL_AFTER = timedelta(hours=14)
# 이보다 오래 멈추면 /health/data 가 503 (외부 모니터용)
UNHEALTHY_AFTER = timedelta(hours=36)

_ERROR_MAX_CHARS = 2000


def now_kst() -> datetime:
    return datetime.now(KST)


def start_run(trigger: str) -> int | None:
    """수집 시도 시작을 기록하고 run id 반환.

    collect_prices 본체의 세션과 분리된 짧은 세션을 쓴다 — 수집이 실패해
    롤백되더라도 "시도했다"는 기록은 남아야 한다.
    """
    db = SessionLocal()
    try:
        run = CollectionRun(started_at=now_kst(), trigger=trigger, ok=False)
        db.add(run)
        db.commit()
        return run.id
    except Exception as e:  # 기록 실패가 수집 자체를 막아선 안 된다
        logger.warning(f"[수집기록] 시작 기록 실패: {e}")
        db.rollback()
        return None
    finally:
        db.close()


def finish_run(
    run_id: int | None,
    *,
    ok: bool,
    national: int = 0,
    regional: int = 0,
    error: str | None = None,
) -> None:
    if run_id is None:
        return
    db = SessionLocal()
    try:
        run = db.get(CollectionRun, run_id)
        if run is None:
            return
        run.finished_at = now_kst()
        run.ok = ok
        run.national_saved = national
        run.regional_saved = regional
        run.error = error[:_ERROR_MAX_CHARS] if error else None
        db.commit()
    except Exception as e:
        logger.warning(f"[수집기록] 종료 기록 실패: {e}")
        db.rollback()
    finally:
        db.close()


def _scalar(stmt) -> datetime | None:
    db = SessionLocal()
    try:
        return db.execute(stmt).scalar_one_or_none()
    except Exception as e:
        logger.warning(f"[수집기록] 조회 실패: {e}")
        return None
    finally:
        db.close()


def last_success_at() -> datetime | None:
    return _scalar(
        select(CollectionRun.finished_at)
        .where(CollectionRun.ok.is_(True))
        .order_by(CollectionRun.finished_at.desc())
        .limit(1)
    )


def last_run_at() -> datetime | None:
    return _scalar(
        select(CollectionRun.started_at)
        .order_by(CollectionRun.started_at.desc())
        .limit(1)
    )


def is_stalled_since(
    last_ok: datetime | None,
    now: datetime,
    threshold: timedelta = STALL_AFTER,
) -> bool:
    """정체 판정 규칙(순수 함수). 성공 기록이 아예 없으면 정체로 본다."""
    if last_ok is None:
        return True
    return now - last_ok > threshold


def is_stalled(threshold: timedelta = STALL_AFTER) -> bool:
    """마지막 성공 수집이 threshold를 넘었는지."""
    return is_stalled_since(last_success_at(), now_kst(), threshold)


def get_data_health(db: Session) -> dict:
    """전국 평균 기준 신선도 요약 + 마지막 수집 시각.

    홈 렌더처럼 품목별로 쿼리하지 않고 집계 한 방으로 끝낸다 — 외부 모니터가
    자주 호출하는 엔드포인트라 가벼워야 한다.
    """
    today = today_kst()
    # 사용자가 실제로 보는 기준과 같아야 한다 — 전국 평균이 끊긴 품목은 조사 지역
    # 평균으로 대체되므로(price_service.apply_regional_average_fallback) 여기서도
    # 같은 규칙을 쓴다. 전국 평균만 세면 화면은 6종 stale인데 모니터는 8종이라
    # 보고 혼란스럽다.
    row = db.execute(
        text("""
            WITH nat AS (
                SELECT item_id, max(recorded_date) AS d
                FROM price_history
                WHERE source = 'kamis' AND region_code = ''
                GROUP BY item_id
            ),
            reg AS (
                SELECT item_id, max(recorded_date) AS d FROM (
                    SELECT item_id, recorded_date
                    FROM price_history
                    WHERE source = 'kamis' AND region_code <> ''
                      AND recorded_date >= :regional_since
                    GROUP BY item_id, recorded_date
                    HAVING count(*) >= :min_regions
                ) x
                GROUP BY item_id
            ),
            effective AS (
                SELECT nat.item_id,
                       CASE
                         WHEN (:today - nat.d) > :delayed
                              AND reg.d IS NOT NULL
                              AND (:today - reg.d) <= :delayed
                         THEN reg.d ELSE nat.d
                       END AS d
                FROM nat LEFT JOIN reg ON reg.item_id = nat.item_id
            )
            SELECT count(*)                                        AS total,
                   count(*) FILTER (WHERE (:today - d) <= :fresh)  AS fresh,
                   count(*) FILTER (WHERE (:today - d) > :delayed) AS stale,
                   max(d)                                          AS last_data_date
            FROM effective
        """),
        {
            "today": today,
            "fresh": FRESH_MAX_DAYS,
            "delayed": DELAYED_MAX_DAYS,
            "regional_since": today - timedelta(days=REGIONAL_LOOKBACK_DAYS),
            "min_regions": MIN_REGIONS_FOR_AVERAGE,
        },
    ).one()

    last_ok = last_success_at()
    last_try = last_run_at()
    now = now_kst()
    hours_since_success = round((now - last_ok).total_seconds() / 3600, 1) if last_ok else None

    return {
        "status": "ok" if not is_stalled_since(last_ok, now, UNHEALTHY_AFTER) else "stalled",
        "last_success_at": last_ok.astimezone(KST).isoformat() if last_ok else None,
        "last_run_at": last_try.astimezone(KST).isoformat() if last_try else None,
        "hours_since_success": hours_since_success,
        "last_data_date": row.last_data_date.isoformat() if row.last_data_date else None,
        "item_count": row.total,
        "fresh_count": row.fresh,
        "stale_count": row.stale,
        "fresh_ratio": round(row.fresh / row.total, 3) if row.total else 0.0,
    }


# 전국 평균이 지역 데이터보다 이만큼 뒤처지면 소스 쪽 이상으로 본다.
# 2026-12 실측: 평소 전국은 지역보다 0~2일 뒤처진다. 12-01에 멈췄을 때 8일까지 벌어졌다.
NATIONAL_LAG_ALERT_DAYS = 5


def is_national_stalled(
    national_latest, regional_latest, threshold: int = NATIONAL_LAG_ALERT_DAYS
) -> bool:
    """전국 평균이 지역 데이터보다 과하게 뒤처졌는가 (순수 함수).

    공공데이터포털은 전국 평균(`recent/price`)과 지역별(`perDay/price`)을 다른
    엔드포인트로 준다. 2026-12-01 이후 지역은 매일 들어오는데 전국만 8일째
    멈춘 적이 있다. 홈 기본값이 전국 평균이라 사용자에게는 일주일 전 가격이
    보였는데, 수집은 "성공"으로 기록돼 아무도 눈치채지 못했다.

    둘 중 하나라도 없으면 판단하지 않는다 — 데이터가 아예 없는 건 다른 문제다.
    """
    if national_latest is None or regional_latest is None:
        return False
    return (regional_latest - national_latest).days >= threshold


def national_lag_dates(db: Session) -> tuple[object, object]:
    """(전국 최신 조사일, 지역 최신 조사일). 없으면 None."""
    national = db.execute(
        text("select max(recorded_date) from price_history where region_code = ''")
    ).scalar()
    regional = db.execute(
        text("select max(recorded_date) from price_history where region_code <> ''")
    ).scalar()
    return national, regional
