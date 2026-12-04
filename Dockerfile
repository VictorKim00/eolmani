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
COPY alembic.ini ./

# 컨테이너 타임존을 KST로 — 로그 타임스탬프가 /health/data 등 다른 출력과
# 같은 기준이 되고, 혹시 남은 naive 날짜 계산도 한국 기준이 된다(2차 방어).
ENV TZ=Asia/Seoul

# 포트
EXPOSE 8000

# DB 마이그레이션 → 앱 실행
CMD uv run alembic upgrade head && \
    uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
