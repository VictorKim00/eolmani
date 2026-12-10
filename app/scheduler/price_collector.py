"""
APScheduler 설정 및 가격 수집 작업.
매일 06:00 / 15:00 (Asia/Seoul) 공공데이터포털 API로 전 지역·전 품목 가격을 수집해 DB에 적재한다.

수집 순서:
  1) 최근일자 API (전국 평균) — 품목당 1 call, 최신가 + 1주전/1개월전 기준가
  2) 기간별 API (지역별)     — 품목당 1 call (sgg_cd 미지정 → 전 지역 한번에)
"""

import asyncio
import logging
from collections import Counter
from datetime import date, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from app.database import SessionLocal
from app.models.item import Item
from app.models.price_history import PriceHistory
from app.services.alerts import notify
from app.services.collection_health import (
    STALL_AFTER,
    UNHEALTHY_AFTER,
    finish_run,
    is_stalled,
    last_success_at,
    start_run,
    is_national_stalled,
    national_lag_stats,
)
from app.services.freshness import KST, today_kst
from app.services.heartbeat import ping as heartbeat_ping
from app.services.price_cache import invalidate as invalidate_price_cache
from app.services.price_service import (
    CHAIN_ERROR_ALERT_PCT,
    chain_estimate_accuracy,
    is_chain_estimate_broken,
)
from app.services.kamis_client import (
    _parse_price,
    fetch_per_day,
    fetch_recent,
    find_grade_row,
    group_by_region,
)
from app.services.regions import REGION_CODES

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="Asia/Seoul")

_CALL_INTERVAL = 0.3  # data.go.kr API 호출 간격 (초)

# 수집은 2~3분 걸린다. 스케줄·워치독·자가치유·수동 트리거가 겹쳐도 한 번만 돌게 막는다.
_collect_lock = asyncio.Lock()

# APScheduler 기본 misfire_grace_time은 1초다. 동기 DB 호출로 이벤트 루프가
# 막히면 06:00 트리거가 1초만 늦어도 그날 실행이 조용히 폐기된다(실제 발생).
_MISFIRE_GRACE_SECONDS = 3600

# "최근 날짜로 저장된 게 있는가"를 판단하는 창.
# 최근일자 API는 품종별 마지막 조사 행을 계속 돌려주므로, 제철이 끝난 품종도
# 그 옛 날짜로 매일 다시 저장된다(월동배추의 5/18 행). 그래서 단순히 "저장 0건"
# 으로는 매핑 이상을 못 잡는다 — 최근 날짜 저장분만 센다.
_RECENT_SAVE_WINDOW_DAYS = 7

# 지역별 소매가는 조사일로부터 며칠 늦게 공표된다. 수집 시점의 "오늘"만 조회하면
# 항상 0건이 되므로, 매 수집마다 최근 N일 구간을 다시 훑어 누락분을 채운다.
_REGIONAL_LOOKBACK_DAYS = 5

# 주 1회(월요일)와 수동 수집 때는 더 긴 구간을 훑어, 5일 창 밖으로 밀려난 오염을
# 거둬들인다. 소스가 조사 품종을 바꾸거나 지역이 조사를 멈추면, 그 전에 저장된
# 행은 날짜가 최신이라 freshness 경고에도 안 걸린 채 계속 표시된다.
_REGIONAL_DEEP_LOOKBACK_DAYS = 35


def _upsert(db, item_id: int, price: float, recorded_date: date, region_code: str) -> None:
    db.execute(
        insert(PriceHistory)
        .values(
            item_id=item_id,
            price=price,
            recorded_date=recorded_date,
            source="kamis",
            region_code=region_code,
        )
        .on_conflict_do_update(
            constraint="uq_price_item_date_source_region",
            set_={"price": price},
        )
    )


def _insert_ignore(db, item_id: int, price: float, recorded_date: date, region_code: str) -> None:
    db.execute(
        insert(PriceHistory)
        .values(
            item_id=item_id,
            price=price,
            recorded_date=recorded_date,
            source="kamis",
            region_code=region_code,
        )
        .on_conflict_do_nothing(constraint="uq_price_item_date_source_region")
    )


async def _collect_national(
    db, items: list[Item], skipped: Counter, saved_by_item: Counter
) -> int:
    """최근일자 API → 전국 평균 가격 수집."""
    saved = 0
    for item in items:
        try:
            await asyncio.sleep(_CALL_INTERVAL)
            rows = await fetch_recent(
                item.kamis_category_code,
                item.kamis_item_code,
                item.kamis_kind_code or None,
            )
            row = find_grade_row(rows, item.kamis_rank, item.kamis_kind_code or None, item.code, item.unit)
            if row is None:
                skipped[item.code] += 1
                continue

            exmn_ymd_str = row.get("exmn_ymd", "")
            if not exmn_ymd_str:
                continue
            price_date = date.fromisoformat(exmn_ymd_str)

            price = _parse_price(row.get("exmn_dd_prc"))
            if price:
                _upsert(db, item.id, price, price_date, "")
                saved += 1
                if price_date >= today_kst() - timedelta(days=_RECENT_SAVE_WINDOW_DAYS):
                    saved_by_item[item.code] += 1

                avg_prc = _parse_price(row.get("yy1_bfr_prc"))
                if avg_prc:
                    item.avg_year_price = avg_prc

            ww1 = _parse_price(row.get("ww1_bfr_prc"))
            if ww1:
                _insert_ignore(db, item.id, ww1, price_date - timedelta(days=7), "")

            mm1 = _parse_price(row.get("mm1_bfr_prc"))
            if mm1:
                _insert_ignore(db, item.id, mm1, price_date - timedelta(days=30), "")

        except Exception as e:
            logger.warning(f"[전국/{item.code}] 최근일자 실패: {e}")

    return saved


async def _collect_regional(
    db,
    items: list[Item],
    today: date,
    skipped: Counter,
    api_rows: Counter,
    saved_by_item: Counter,
    variety_share: dict[str, tuple[float, str, float]] | None = None,
    deep: bool = False,
    expired: Counter | None = None,
) -> int:
    """기간별 API → 지역별 가격 수집 (품목당 1 call, 전 지역·최근 N일 포함).

    소매가 공표 지연 때문에 today 단일일이 아니라 [today-LOOKBACK, today] 구간을
    매번 다시 훑어 insert-ignore 한다. 지역별 값은 사후 정정될 수 있어 upsert.
    """
    lookback = _REGIONAL_DEEP_LOOKBACK_DAYS if deep else _REGIONAL_LOOKBACK_DAYS
    date_from = (today - timedelta(days=lookback)).strftime("%Y%m%d")
    date_to = today.strftime("%Y%m%d")
    saved = 0

    for item in items:
        try:
            await asyncio.sleep(_CALL_INTERVAL)
            rows = await fetch_per_day(
                item.kamis_category_code,
                item.kamis_item_code,
                date_from,
                date_to,
                item.kamis_kind_code or None,
            )
            if not rows:
                continue

            api_rows[item.code] += len(rows)
            if variety_share is not None and item.kamis_kind_code:
                share = _variety_share(rows, item.kamis_kind_code)
                if share is not None:
                    variety_share[item.code] = share
            by_region = group_by_region(rows)
            for sgg_cd, region_rows in by_region.items():
                # '1000'=전국(축산 등 recent API에 없는 품목), 그 외 시군구 코드
                if sgg_cd == "1000":
                    target_region = ""
                elif sgg_cd in REGION_CODES and sgg_cd != "":
                    target_region = sgg_cd
                else:
                    continue

                # 지역·날짜별로 등급 매칭 후 적재
                by_date: dict[str, list[dict]] = {}
                for r in region_rows:
                    by_date.setdefault(r.get("exmn_ymd", ""), []).append(r)

                for ymd, date_rows in by_date.items():
                    if not ymd:
                        continue
                    row = find_grade_row(date_rows, item.kamis_rank, item.kamis_kind_code or None, item.code, item.unit)
                    if row is None:
                        skipped[item.code] += 1
                        # 그 지역이 그날 조사는 했는데(date_rows 존재) 우리 품종이
                        # 없다 → 저장돼 있던 값은 다른 품종에서 온 것이다. 지운다.
                        # 건너뛰기만 하면 그 행이 '최신 가격'으로 영원히 남는다.
                        if expired is not None:
                            gone = _delete_regional_row(
                                db, item.id, target_region, date.fromisoformat(ymd)
                            )
                            if gone:
                                expired[item.code] += gone
                        continue
                    price = _parse_price(row.get("exmn_dd_prc"))
                    if not price:
                        continue
                    price_date = date.fromisoformat(ymd)
                    if target_region == "":
                        # 전국 평균은 최근일자 API가 이미 upsert했을 수 있으므로 DO NOTHING
                        _insert_ignore(db, item.id, price, price_date, "")
                    else:
                        _upsert(db, item.id, price, price_date, target_region)
                    saved += 1
                    if price_date >= today - timedelta(days=_RECENT_SAVE_WINDOW_DAYS):
                        saved_by_item[item.code] += 1

        except Exception as e:
            logger.warning(f"[지역/{item.code}] 기간별 실패: {e}")

    return saved


def _delete_regional_row(db, item_id: int, region_code: str, recorded_date: date) -> int:
    """그 지역·그 날짜에 우리 품종이 조사되지 않았음이 확인된 행을 지운다.

    **왜 지워야 하나**: 엄격 매칭(커밋 2123366)은 *새로* 틀린 값이 들어오는 건
    막지만, 그 전에 저장된 행은 손대지 않는다. 고양의 "고등어"에 수입산(염장)
    1손 가격 14,900원이 남아 있었다 — 실제 국산 신선냉장은 4,900원대다. 날짜가
    최신이라 '오래된 가격' 경고에도 안 걸리고, 품목 단위 freshness로도 안 잡힌다.

    근거가 분명할 때만 지운다 — "그날 그 지역에 조사 행이 분명히 있는데
    우리 품종만 없다". 지역이 그날 아예 조사를 안 했으면 호출되지 않는다.
    """
    return db.execute(
        delete(PriceHistory).where(
            PriceHistory.item_id == item_id,
            PriceHistory.region_code == region_code,
            PriceHistory.recorded_date == recorded_date,
        )
    ).rowcount


def _variety_share(rows: list[dict], kind_code: str) -> tuple[float, str, float] | None:
    """최신 조사일 기준, 우리 품종이 조사 지역 중 몇 %인지.

    반환: (우리 점유율%, 1위 품종명, 1위 점유율%). 최신일 행이 없으면 None.

    같은 품목 안에서 조사 품종은 계절마다 교대한다. 주력 품종은 대부분의 지역에서
    조사되므로 점유율이 높고, 철이 지난 품종은 몇 곳에만 남는다. 실측 분포에서
    정상 품목의 최저가 51.6%(오이), 어긋난 사과(홍로)가 6.8%로 뚜렷이 갈린다.
    """
    if not rows:
        return None
    newest = max((r.get("exmn_ymd") or "") for r in rows)
    latest = [r for r in rows if (r.get("exmn_ymd") or "") == newest]
    if not latest:
        return None

    counts: Counter = Counter(r.get("vrty_cd") for r in latest)
    total = sum(counts.values())
    if not total:
        return None

    mine = counts.get(kind_code, 0) / total * 100
    top_cd, top_n = counts.most_common(1)[0]
    top_nm = next(
        (r.get("vrty_nm") or "?" for r in latest if r.get("vrty_cd") == top_cd), "?"
    )
    return (mine, top_nm, top_n / total * 100)


# 점유율만으로는 부족하다. 풋고추처럼 품종이 애초에 잘게 쪼개진 품목이 있다
# (꽈리 26.9% · 청양 26.9% · 오이맛 26.3% · 녹광 19.9%) — 우리가 녹광을 쥔 건
# 정상인데 절대 점유율은 20% 아래다. 그래서 **1위와의 배수**를 함께 본다.
#   사과(어긋남) : 6.8% vs 후지 53.4% = 7.9배  → 플래그
#   풋고추(정상) : 19.9% vs 꽈리 26.9% = 1.4배  → 통과
_VARIETY_SHARE_FLOOR = 20.0

# 고아 행이 이만큼 한꺼번에 지워지면 조사 구성이 바뀐 것이다
_EXPIRED_ALERT_THRESHOLD = 20
_VARIETY_TOP_RATIO = 2.0


def _is_minority(share: tuple[float, str, float]) -> bool:
    """우리 품종이 비주력으로 밀려났는가. 점유율이 낮고 **동시에** 1위와 격차가 클 때만."""
    mine, _, top_pct = share
    return mine < _VARIETY_SHARE_FLOOR and top_pct >= _VARIETY_TOP_RATIO * mine


def _find_variety_drift(
    items: list[Item], variety_share: dict[str, tuple[float, str, float]]
) -> list[str]:
    """우리 품종이 비주력으로 밀려난 품목을 찾는다.

    `_find_mapping_drift`는 "데이터가 하나도 안 들어올 때"만 잡는다. 하지만 철이
    지난 품종도 소수 지역에서는 계속 조사되므로 저장이 일어나고, 그 사이 가격은
    비주력 품종 값이 된다. 2026-09에 사과를 후지→홍로로 바꾼 뒤 12월까지 홍로
    가격(22,458원)이 "사과"로 나갔던 게 이 경우다 — 후지는 18,202원이었다.

    **그룹은 한 덩어리로 본다.** 배추·무·포도처럼 품종별 형제 품목이 있으면
    비시즌 품종이 밀려나는 건 정상이다 — 형제 중 하나가 주력이면 문제없다.
    """
    by_group: dict[str, list[Item]] = {}
    singles: list[Item] = []
    for item in items:
        if item.group_code:
            by_group.setdefault(item.group_code, []).append(item)
        else:
            singles.append(item)

    def healthy(group: list[Item]) -> bool:
        """그룹 안에 주력 품종을 쥔 형제가 하나라도 있으면 건강하다."""
        return any(
            not _is_minority(variety_share[i.code])
            for i in group
            if i.code in variety_share
        )

    flagged: list[str] = []
    for item in singles:
        share = variety_share.get(item.code)
        if share and _is_minority(share):
            mine, top_nm, top_pct = share
            flagged.append(f"{item.code}(우리 {mine:.1f}% ↔ {top_nm} {top_pct:.1f}%)")

    for code, group in by_group.items():
        if any(i.code in variety_share for i in group) and not healthy(group):
            flagged.append(f"{code}(그룹 전체가 비주력)")

    return sorted(flagged)


def _find_mapping_drift(
    items: list[Item], api_rows: Counter, saved_by_item: Counter
) -> list[str]:
    """조사 품종·등급·단위가 바뀌어 매핑을 손봐야 하는 품목을 찾는다.

    판단: 기간별 API가 **최근 구간에** 데이터를 주는데 최근 날짜로 하나도 저장되지
    않았다면 매핑이 현재 조사와 어긋난 것이다. (최근일자 API는 품종별 '마지막'
    행을 계속 돌려주므로 세지 않는다 — 제철 끝난 품목까지 걸린다.)

    단, **그룹은 한 덩어리로 본다.** 배추는 봄·가을·월동이 계절마다 번갈아
    조사되므로 월동배추가 지금 비는 건 정상이다. 같은 그룹에서 아무도 최근
    데이터를 못 받을 때만 매핑 문제로 본다.
    """
    by_group: dict[str, list[Item]] = {}
    singles: list[Item] = []
    for item in items:
        if item.group_code:
            by_group.setdefault(item.group_code, []).append(item)
        else:
            singles.append(item)

    def drifted(group: list[Item]) -> bool:
        has_api = any(api_rows[i.code] > 0 for i in group)
        has_save = any(saved_by_item[i.code] > 0 for i in group)
        return has_api and not has_save

    flagged = [i.code for i in singles if drifted([i])]
    flagged += [f"{code}(그룹)" for code, group in by_group.items() if drifted(group)]
    return sorted(flagged)


# 전국 평균 정지는 **상태**다. 매 수집마다 알리면 공표가 몇 주 멈출 때
# 6시간마다 같은 말을 반복한다 — 상시로 켜진 경고는 정보가 아니라 소음이고,
# 진짜 변화가 생겨도 무시하게 된다. 시작할 때와 풀릴 때만 알린다.
# None = 아직 모름(재기동 직후). 그때 한 번은 현재 상태를 알린다.
_national_stalled: bool | None = None


def reset_national_lag_state() -> None:
    """테스트용 상태 초기화."""
    global _national_stalled
    _national_stalled = None


async def _report_national_lag(db) -> None:
    """전국 평균 공표 정지를 상태 변화 시점에만 알린다."""
    global _national_stalled

    lagging, comparable, median_lag = national_lag_stats(db)
    stalled = is_national_stalled(lagging, comparable)
    was = _national_stalled
    _national_stalled = stalled

    if stalled and was is not True:
        logger.warning(
            f"[전국 평균 정지] {lagging}/{comparable}종이 지역보다 뒤처짐 "
            f"(중앙 {median_lag}일)"
        )
        await notify(
            f"📉 얼마니 전국 평균 공표가 멈췄습니다.\n"
            f"{comparable}종 중 {lagging}종이 지역 데이터보다 뒤처짐 (중앙 {median_lag}일)\n"
            f"화면은 지역 가격 변화로 추정해 메우고 있어 정상 동작합니다. "
            f"공표가 재개되면 자동으로 공식 가격으로 돌아가고 다시 알려드립니다.",
            key="national_lag",
        )
    elif not stalled and was is True:
        logger.info(f"[전국 평균 복구] {lagging}/{comparable}종만 뒤처짐")
        await notify(
            "✅ 얼마니 전국 평균 공표가 재개됐습니다.\n"
            "추정값이 물러나고 공식 가격으로 돌아갔습니다.",
            key="national_lag_recovered",
        )


async def collect_prices(trigger: str = "schedule") -> None:
    """공공데이터포털 API → 전국 + 지역별 가격 수집 → DB 적재.

    trigger: schedule | startup | watchdog | selfheal | admin — 어느 경로로
    실행됐는지 collection_run에 남겨, 자동 수집이 죽었는지 사후에 알 수 있게 한다.
    """
    if _collect_lock.locked():
        logger.info(f"[수집 건너뜀] 이미 진행 중 (trigger={trigger})")
        return

    async with _collect_lock:
        today = today_kst()
        run_id = start_run(trigger)
        logger.info(f"[수집 시작] {today} trigger={trigger} run={run_id}")

        db = SessionLocal()
        national = regional = 0
        try:
            items: list[Item] = db.query(Item).all()
            skipped: Counter = Counter()
            api_rows: Counter = Counter()
            saved_by_item: Counter = Counter()
            variety_share: dict[str, tuple[float, str, float]] = {}
            expired: Counter = Counter()
            # 월요일과 수동 수집 때는 긴 구간을 훑어 5일 창 밖의 오염까지 거둔다
            deep = today.weekday() == 0 or trigger == "admin"

            national = await _collect_national(db, items, skipped, saved_by_item)
            db.commit()
            logger.info(f"[수집/전국] {national}건")

            regional = await _collect_regional(
                db, items, today, skipped, api_rows, saved_by_item, variety_share,
                deep=deep, expired=expired,
            )
            db.commit()
            logger.info(f"[수집/지역] {regional}건")

            if expired:
                total_expired = sum(expired.values())
                top = ", ".join(f"{code}:{n}" for code, n in expired.most_common(8))
                logger.warning(
                    f"[오염 행 정리] {total_expired}행 삭제 — 그 지역이 조사는 "
                    f"했으나 우리 품종이 없어 다른 품종 값이 남아 있던 행입니다: {top}"
                )
                # 평상시엔 0건이다. 한꺼번에 많이 지워졌다면 조사 구성이 바뀐 것이라
                # 사람이 봐야 한다. 소량은 지역별 품종 교대로 늘 생기므로 알리지 않는다.
                if total_expired >= _EXPIRED_ALERT_THRESHOLD:
                    await notify(
                        f"🧹 얼마니 오염 행 {total_expired}행 정리됨\n{top}\n"
                        f"조사 품종 구성이 바뀐 품목이 있는지 확인이 필요합니다.",
                        key="expired",
                    )

            if skipped:
                # 지역마다 조사 품종·등급이 달라 일부 건너뛰는 건 정상이다.
                top = ", ".join(f"{code}:{n}" for code, n in skipped.most_common(8))
                logger.info(f"[수집/건너뜀] 품종·등급 불일치 {sum(skipped.values())}건 — {top}")

            # 기간별 API가 **최근 구간에** 그 품목 데이터를 주는데 한 건도 저장되지
            # 않았다면, 조사 품종·등급·단위가 바뀐 것이다(계절 교체).
            # 제철이 끝나 최근 구간에 아무것도 없는 품목은 여기 안 걸린다 — 정상이다.
            # (최근일자 API는 품종별 '마지막' 행을 계속 돌려주므로 세지 않는다)
            # 최근 창 안에 저장된 게 하나도 없으면 매핑이 현재 조사와 어긋난 것이다
            # 품종이 비주력으로 밀려난 품목(데이터는 오는데 값이 틀린 경우)
            variety_drift = _find_variety_drift(items, variety_share)
            if variety_drift:
                logger.warning(
                    f"[품종 점검 필요] {len(variety_drift)}개 — 우리 품종이 조사 지역의 "
                    f"{_VARIETY_SHARE_FLOOR:.0f}% 미만으로 밀려났습니다(비주력 품종 가격이 "
                    f"나가는 중일 수 있습니다): {', '.join(variety_drift)}"
                )
                # 사과가 홍로로 23% 비싸게 나갔던 게 이 경우다 — 사람이 봐야 고친다
                await notify(
                    f"🥬 얼마니 품종 매핑 점검 필요 ({len(variety_drift)}종)\n"
                    f"{chr(10).join(variety_drift[:5])}\n"
                    f"비주력 품종 가격이 나가는 중일 수 있습니다.",
                    key="variety",
                )

            needs_review = _find_mapping_drift(items, api_rows, saved_by_item)
            if needs_review:
                logger.warning(
                    f"[매핑 점검 필요] {len(needs_review)}개 — 기간별 API에 데이터가 있는데 "
                    f"최근 날짜로 하나도 저장되지 않았습니다(품종·등급·단위 변경 의심): "
                    f"{', '.join(needs_review)}"
                )

            # 전국 평균만 멈추는 경우: 수집은 성공인데 홈 기본값이 일주일 전 가격이 된다.
            await _report_national_lag(db)

            # 연쇄 추정 채점 — 공식값이 들어온 구간에서 "우리라면 뭐라고 했을까"를
            # 대조한다. 추정은 조용히 틀리기 시작할 수 있어서 채점이 필요하다.
            errors = chain_estimate_accuracy(db)
            if errors:
                bad = [f"{c} {e:.0f}%" for c, e in errors if e > CHAIN_ERROR_ALERT_PCT]
                logger.info(
                    f"[연쇄 추정 채점] {len(errors)}종 · 5% 초과 {len(bad)}종"
                    + (f" — {', '.join(bad[:8])}" if bad else "")
                )
                if is_chain_estimate_broken(errors):
                    await notify(
                        f"🧮 얼마니 전국 평균 추정이 맞지 않습니다.\n"
                        f"{len(errors)}종 중 {len(bad)}종이 5% 넘게 빗나갔습니다.\n"
                        f"{', '.join(bad[:8])}\n"
                        f"지역 구성이나 전국 산출 방식이 바뀌었을 수 있습니다.",
                        key="chain_error",
                    )

            logger.info(f"[수집 완료] {today} — total {national + regional}건")
            finish_run(run_id, ok=True, national=national, regional=regional)
            invalidate_price_cache()
            # 바깥 감시에 "살아 있다" 신호. 이게 끊기면 Healthchecks가 알려준다 —
            # 컨테이너가 죽어 우리 알림이 나갈 수 없는 상황을 잡는 유일한 경로다.
            await heartbeat_ping()

        except Exception as e:
            logger.error(f"[수집 오류] {e}", exc_info=True)
            db.rollback()
            finish_run(run_id, ok=False, national=national, regional=regional, error=repr(e))
            await heartbeat_ping("/fail")
        finally:
            db.close()


async def collect_if_stalled(trigger: str) -> bool:
    """마지막 성공 수집이 오래됐으면 수집한다. 실행했으면 True.

    스케줄 트리거가 폐기되거나 스케줄러 자체가 죽어도 복구되게 하는 안전망.
    """
    if not is_stalled():
        return False
    hours = int(STALL_AFTER.total_seconds() // 3600)
    logger.warning(
        f"[수집 정체 감지] 마지막 성공 수집이 {hours}시간 초과 — "
        f"{trigger} 경로로 복구 시도"
    )
    await collect_prices(trigger=trigger)

    # 복구를 시도했는데도 36시간을 넘긴 상태면 자동 복구로는 안 되는 상황이다.
    # 이때만 사람을 부른다 (한두 번의 실패는 워치독·자가치유가 알아서 메운다).
    if is_stalled(UNHEALTHY_AFTER):
        last_ok = last_success_at()
        unhealthy_hours = int(UNHEALTHY_AFTER.total_seconds() // 3600)
        await notify(
            f"⚠️ 얼마니 가격 수집이 {unhealthy_hours}시간 넘게 복구되지 않습니다.\n"
            f"마지막 성공 수집: {last_ok.astimezone(KST).isoformat() if last_ok else '기록 없음'}\n"
            f"자동 복구 시도: {trigger}\n"
            f"상태 확인: https://www.eolmani.com/health/data"
        )
    return True


async def backfill_prices(date_from: date, date_to: date) -> None:
    """누락 날짜 백필용. 날짜 범위로 기간별 API 호출."""
    from_str = date_from.strftime("%Y%m%d")
    to_str = date_to.strftime("%Y%m%d")
    logger.info(f"[백필 시작] {date_from} ~ {date_to}")

    db = SessionLocal()
    try:
        items: list[Item] = db.query(Item).all()
        total = 0

        for item in items:
            try:
                await asyncio.sleep(_CALL_INTERVAL)
                rows = await fetch_per_day(
                    item.kamis_category_code,
                    item.kamis_item_code,
                    from_str,
                    to_str,
                    item.kamis_kind_code or None,
                )
                by_region = group_by_region(rows)

                for sgg_cd, region_rows in by_region.items():
                    if sgg_cd == "1000":
                        target_region = ""
                    elif sgg_cd in REGION_CODES and sgg_cd != "":
                        target_region = sgg_cd
                    else:
                        continue
                    by_date: dict[str, list[dict]] = {}
                    for row in region_rows:
                        d = row.get("exmn_ymd", "")
                        by_date.setdefault(d, []).append(row)

                    for ymd, date_rows in by_date.items():
                        row = find_grade_row(date_rows, item.kamis_rank, item.kamis_kind_code or None, item.code, item.unit)
                        if row is None:
                            continue
                        price = _parse_price(row.get("exmn_dd_prc"))
                        if not price or not ymd:
                            continue
                        _insert_ignore(db, item.id, price, date.fromisoformat(ymd), target_region)
                        total += 1

            except Exception as e:
                logger.warning(f"[백필/{item.code}] 실패: {e}")

        db.commit()
        logger.info(f"[백필 완료] {date_from}~{date_to} — {total}건")

    except Exception as e:
        logger.error(f"[백필 오류] {e}", exc_info=True)
        db.rollback()
    finally:
        db.close()


def start_scheduler() -> None:
    scheduler.add_job(
        collect_prices,
        CronTrigger(hour=6, minute=0),
        misfire_grace_time=_MISFIRE_GRACE_SECONDS,
        id="collect_morning",
        replace_existing=True,
    )
    scheduler.add_job(
        collect_prices,
        CronTrigger(hour=15, minute=0),
        misfire_grace_time=_MISFIRE_GRACE_SECONDS,
        id="collect_afternoon",
        replace_existing=True,
    )
    # 위 두 트리거가 어떤 이유로든 실행되지 않았을 때 메우는 워치독
    scheduler.add_job(
        collect_if_stalled,
        IntervalTrigger(minutes=30),
        kwargs={"trigger": "watchdog"},
        misfire_grace_time=_MISFIRE_GRACE_SECONDS,
        id="collect_watchdog",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("스케줄러 시작 — 매일 06:00 / 15:00 수집 + 30분 간격 정체 감시")


def stop_scheduler() -> None:
    scheduler.shutdown(wait=False)
    logger.info("스케줄러 종료")
