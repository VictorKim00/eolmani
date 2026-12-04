"""
신호등 판단 서비스.
가중치: 작년 같은 날 50% + 1개월 30% + 1주일 20%
작년 데이터 없을 때는 [0.30, 0.20] → total_weight=0.50 정규화 → 실효 60%/40%.

⚠ change_avg의 기준은 "평년"(여러 해 평균)이 아니라 공공데이터포털
yy1_bfr_prc = **작년 같은 날 가격 1개**다. 이 API에는 평년 필드가 없다.
UI 표기도 "작년 이맘때"로 통일돼 있으니 되돌리지 말 것.

freshness가 'stale'(마지막 조사 31일 초과)인 품목은 신호를 내지 않는다(None).
오래된 가격으로 "지금 살 때"라고 말하면 서비스 신뢰가 깨지기 때문.
"""

from app.services.freshness import is_judgeable


def compute_signal(
    change_avg: float | None,
    change_30d: float | None,
    change_7d: float | None,
    freshness: str = "fresh",
) -> str | None:
    """
    종합 점수 ≤ -5% → 'green' (살 때)
              -5%~+5% → 'yellow' (보통)
              ≥ +5% → 'red' (비쌈)
    freshness='stale' → None (구매 타이밍 판단 안 함)
    """
    if not is_judgeable(freshness):
        return None

    scores: list[float] = []
    weights: list[float] = []

    if change_avg is not None:
        scores.append(change_avg)
        weights.append(0.50)
    if change_30d is not None:
        scores.append(change_30d)
        weights.append(0.30)
    if change_7d is not None:
        scores.append(change_7d)
        weights.append(0.20)

    if not scores:
        return "yellow"

    total_weight = sum(weights)
    weighted = sum(s * w for s, w in zip(scores, weights)) / total_weight

    if weighted <= -5:
        return "green"
    if weighted >= 5:
        return "red"
    return "yellow"


# None 키 = freshness stale로 판단을 보류한 품목. 템플릿이 signal_label[sig] 로
# 바로 조회하므로 키를 비워두면 렌더가 깨진다.
SIGNAL_LABEL = {"green": "살 때", "yellow": "보통", "red": "비쌈", None: "판단 보류"}
SIGNAL_EMOJI = {"green": "🟢", "yellow": "🟡", "red": "🔴", None: "⚪"}


def get_action(
    signal: str | None,
    change_7d: float | None,
    change_30d: float | None,
    month_stats: dict | None,
    freshness: str = "fresh",
) -> dict:
    """
    신호등 + 변동률 + 월별 통계를 종합해 구매 행동 추천 반환.
    반환: {type, title, reasons}
      type: "buy_now" | "buy_soon" | "neutral" | "wait" | "unknown"(판단 보류)
    """
    if signal is None or not is_judgeable(freshness):
        return {
            "type": "unknown",
            "title": "최신 가격 정보가 없어 구매 타이밍을 판단하지 않습니다",
            "reasons": ["마지막 가격 조사가 30일 넘게 지났습니다"],
        }

    reasons: list[str] = []

    if month_stats:
        pct = month_stats["pct_diff"]
        if pct <= -8:
            reasons.append(f"이번 달은 조사 기간 평균보다 {pct:+.0f}% — 저렴한 시기")
        elif pct <= -3:
            reasons.append(f"이번 달은 조사 기간 평균보다 {pct:+.0f}% — 저렴한 편")
        elif pct >= 8:
            reasons.append(f"이번 달은 조사 기간 평균보다 {pct:+.0f}% — 비싼 시기")
        elif pct >= 3:
            reasons.append(f"이번 달은 조사 기간 평균보다 {pct:+.0f}% — 비싼 편")

    if change_7d is not None:
        if change_7d <= -5:
            reasons.append(f"1주일 전보다 {change_7d:.1f}% 하락 중")
        elif change_7d >= 5:
            reasons.append(f"1주일 전보다 {change_7d:.1f}% 상승 중")

    if change_30d is not None:
        if change_30d <= -8:
            reasons.append(f"30일 전보다 {change_30d:.1f}% 하락")
        elif change_30d >= 8:
            reasons.append(f"30일 전보다 {change_30d:.1f}% 상승")

    if signal == "green":
        falling = change_7d is not None and change_7d < -3
        if falling:
            return {"type": "buy_now", "title": "지금 사두기 좋은 시기입니다", "reasons": reasons}
        return {"type": "buy_soon", "title": "현재 저렴한 편 — 구매 고려해 보세요", "reasons": reasons}

    if signal == "red":
        falling = change_7d is not None and change_7d < -3
        if falling:
            return {"type": "wait", "title": "비싸지만 하락 중 — 1~2주 더 지켜보세요", "reasons": reasons}
        return {"type": "wait", "title": "현재 비싼 시기 — 급하지 않으면 미루세요", "reasons": reasons}

    # yellow
    if not reasons:
        reasons.append("작년 이맘때와 비슷한 가격대")
    return {"type": "neutral", "title": "작년과 비슷한 수준 — 시급하지 않으면 관망 가능", "reasons": reasons}
