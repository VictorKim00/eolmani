"""지역별 품목 페이지 — SEO 자산 확장.

색인 페이지가 67개(품목)뿐이라 검색에 걸릴 면적이 좁았다. 지역별 가격은
24개 도시에서 매일 들어오는데 페이지로 만들지 않고 있었다.

**얇은 페이지 양산은 역효과다.** 그래서 데이터가 있는 조합만 만들고,
색인은 단계적으로 연다.
"""

from app.services.regions import (
    REGION_SLUG,
    REGIONS,
    SEO_REGIONS,
    SLUG_TO_REGION,
)


def test_every_region_has_a_slug() -> None:
    """지역이 추가됐는데 슬러그를 빠뜨리면 그 지역 페이지가 통째로 안 생긴다."""
    codes = {code for code, _ in REGIONS if code}
    assert set(REGION_SLUG) == codes


def test_slugs_are_unique() -> None:
    """슬러그가 겹치면 한 URL이 두 지역을 가리킨다."""
    assert len(SLUG_TO_REGION) == len(REGION_SLUG)


def test_slugs_are_url_safe() -> None:
    for slug in REGION_SLUG.values():
        assert slug.isascii() and slug.islower()
        assert " " not in slug and "/" not in slug


def test_slug_roundtrip() -> None:
    for code, slug in REGION_SLUG.items():
        assert SLUG_TO_REGION[slug] == code


def test_seo_regions_are_real_regions() -> None:
    codes = {code for code, _ in REGIONS if code}
    assert SEO_REGIONS, "색인 대상이 비어 있으면 지역 페이지가 sitemap에 하나도 안 들어간다"
    assert all(c in codes for c in SEO_REGIONS)


def test_seo_rollout_starts_small() -> None:
    """한 번에 24개 지역(약 1,250페이지)을 내면 '얇은 페이지 양산'으로 보인다.

    색인 추이를 보고 늘리기 위해 처음엔 소수로 시작한다. 이 테스트는 그 결정을
    고정하는 게 아니라, 넓힐 때 의식적으로 하도록 만든다.
    """
    codes = {code for code, _ in REGIONS if code}
    assert len(SEO_REGIONS) < len(codes)
