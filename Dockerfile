FROM python:3.12-slim

WORKDIR /app

# uv 설치
COPY --from=ghcr.io/astral-sh/uv:0.11.7 /uv /usr/local/bin/uv

# 의존성 먼저 복사 (레이어 캐시 활용)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# 앱 소스 복사
COPY app/ ./app/
COPY migrations/ ./migrations/
COPY scripts/ ./scripts/
COPY alembic.ini ./

# 컨테이너 타임존을 KST로 — 로그 타임스탬프가 /health/data 등 다른 출력과
# 같은 기준이 되고, 혹시 남은 naive 날짜 계산도 한국 기준이 된다(2차 방어).
ENV TZ=Asia/Seoul

# 포트
EXPOSE 8000

# DB 마이그레이션 → 품목 시드 → 앱 실행
# 품목 정의(KAMIS 품종·등급 코드)는 seed_items.py가 원본이다. 조사 품종이 계절마다
# 바뀌어 코드를 고쳐도 DB에 반영할 방법이 배포와 분리돼 있어서, 코드와 실제 DB가
# 어긋난 채 몇 달이 지나는 일이 있었다. 시드는 upsert라 매 배포마다 돌려도 안전하다.
# 시드가 실패해도 앱은 뜨게 둔다 — 가격 조회는 기존 품목으로 계속 돼야 한다.
CMD uv run alembic upgrade head && \
    (uv run python scripts/seed_items.py || echo "[경고] 품목 시드 실패 — 기존 품목으로 기동") && \
    uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
