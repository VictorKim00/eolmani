"""템플릿이 참조하는 필드가 실제로 스키마에 있는지 검사.

Jinja는 없는 속성을 Undefined(falsy)로 조용히 평가한다. 그래서 홈 히어로 카드의
`item.coupang_url`이 PriceItem에 없는 필드인 걸 아무도 모른 채, 등록된 파트너스
링크 대신 항상 검색 URL 폴백이 나가고 있었다(수수료·추적 유실). 같은 유형의
오타·필드 누락을 렌더 전에 잡기 위한 가드.
"""

import pathlib
import re

import pytest

from app.schemas.price import PriceHistoryResponse, PriceItem

TEMPLATE_DIR = pathlib.Path("app/templates")

# 템플릿 변수명 → 그 변수가 담고 있는 스키마
BINDINGS: list[tuple[str, tuple[str, ...], type]] = [
    # index.html: item=카드/특가/히어로/이벤트 품목, def=그룹 대표, v=그룹 변형, top_deal=최저가
    ("index.html", ("item", "def", "v", "top_deal"), PriceItem),
    # item_detail.html: history=상세 응답
    ("item_detail.html", ("history",), PriceHistoryResponse),
]


def _referenced_attrs(template: str, var_names: tuple[str, ...]) -> set[str]:
    text = (TEMPLATE_DIR / template).read_text()
    pattern = re.compile(r"\b(?:" + "|".join(var_names) + r")\.([A-Za-z_][A-Za-z0-9_]*)")
    return set(pattern.findall(text))


@pytest.mark.parametrize(("template", "var_names", "schema"), BINDINGS)
def test_template_only_uses_declared_fields(
    template: str, var_names: tuple[str, ...], schema: type
) -> None:
    used = _referenced_attrs(template, var_names)
    declared = set(schema.model_fields)
    missing = sorted(used - declared)
    assert not missing, (
        f"{template}이 {schema.__name__}에 없는 필드를 참조합니다: {missing}. "
        "스키마에 추가하거나 템플릿을 고치세요."
    )


def test_coupang_url_is_exposed_on_price_item() -> None:
    """홈 카드의 쿠팡 버튼이 파트너스 추적 URL을 쓸 수 있어야 한다."""
    assert "coupang_url" in PriceItem.model_fields
    assert PriceItem.model_fields["coupang_url"].default is None


# ── 표기 가드 ────────────────────────────────────────────────────

def test_templates_do_not_claim_pyeongnyeon() -> None:
    """화면에 "평년"이라고 쓰지 않는다.

    change_avg의 기준은 공공데이터포털 yy1_bfr_prc = 작년 같은 날 가격 1개이고,
    이 API에 평년(여러 해 평균) 필드는 없다. 2026-09에 데이터 소스가 바뀌면서
    의미가 달라졌는데 표기만 남아 있었다 — SEO meta와 JSON-LD FAQ까지 나갔다.
    """
    offenders = []
    for name in ("index.html", "item_detail.html", "base.html"):
        text = (TEMPLATE_DIR / name).read_text()
        for lineno, line in enumerate(text.splitlines(), 1):
            if "평년" in line:
                offenders.append(f"{name}:{lineno}")
    assert not offenders, f"'평년' 표기가 남아 있습니다: {offenders}"


def test_templates_do_not_claim_long_history() -> None:
    """8개월치 데이터를 "역사적으로"·"연평균"이라고 부르지 않는다."""
    offenders = []
    for name in ("index.html", "item_detail.html", "base.html"):
        text = (TEMPLATE_DIR / name).read_text()
        for lineno, line in enumerate(text.splitlines(), 1):
            if "역사적" in line or "연평균" in line:
                offenders.append(f"{name}:{lineno}")
    assert not offenders, f"과장된 표기가 남아 있습니다: {offenders}"
