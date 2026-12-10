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

# 이 비율 이상의 품목이 뒤처지면 소스 쪽 정지로 본다. 2026-12 사례에서는
# 67종 중 49종(73%)이 12-01에 멈췄고, 축산 11종만 매일 들어왔다.
NATIONAL_LAG_MIN_RATIO = 0.3


def is_national_stalled(
    lagging: int, comparable: int, min_ratio: float = NATIONAL_LAG_MIN_RATIO
) -> bool:
    """전국 평균이 멈춘 품목이 과반 가까이 되는가 (순수 함수).

    **품목별로 비교해야 한다.** 처음엔 전체 max(전국) vs max(지역)으로 쟀는데,
    축산 11종이 매일 전국 데이터를 받아서 max가 늘 최신이었다. 12-01에 멈춘
    49종이 계산에 아예 안 잡혀 감지기가 조용히 아무 일도 하지 않았다.
    헤더 라벨에서 max 대신 최빈값을 쓴 것과 같은 함정이다.

    비교 가능한 품목(전국·지역 둘 다 있는 품목)이 없으면 판단하지 않는다.
    """
    if comparable <= 0:
        return False
    return lagging / comparable >= min_ratio


def national_lag_stats(
    db: Session, threshold: int = NATIONAL_LAG_ALERT_DAYS
) -> tuple[int, int, int]:
    """(뒤처진 품목 수, 비교 가능한 품목 수, 뒤처진 품목의 **중앙** 지연일).

    품목마다 자기 전국 최신일과 자기 지역 최신일을 비교한다.

    최대값이 아니라 중앙값을 쓴다. 비시즌 품목(배추(월동)은 5월이 마지막 전국
    조사)이 섞여 있어 최대값은 210일 같은 숫자가 나오는데, 그러면 "50종이 9일
    뒤처짐"이라는 실제 상황이 재앙처럼 읽힌다.
    """
    row = db.execute(
        text("""
            with per_item as (
                select item_id,
                       max(recorded_date) filter (where region_code = '')  as nat,
                       max(recorded_date) filter (where region_code <> '') as reg
                  from price_history
                 group by item_id
            ),
            cmp as (
                select (reg - nat) as lag_days
                  from per_item
                 where nat is not null and reg is not null
            )
            select
                count(*) filter (where lag_days >= :days)              as lagging,
                count(*)                                              as comparable,
                coalesce(percentile_cont(0.5) within group (
                    order by lag_days
                ) filter (where lag_days >= :days), 0)                as median_lag
              from cmp
        """),
        {"days": threshold},
    ).one()
    return int(row[0]), int(row[1]), int(round(float(row[2])))
