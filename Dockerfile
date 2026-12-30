# syntax=docker/dockerfile:1.7

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.12.16-slim-bookworm AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

FROM python:3.12.16-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    SELLERFLOW_DATABASE_PATH=/tmp/sellerflow.db
RUN groupadd --gid 10001 sellerflow \
    && useradd --uid 10001 --gid sellerflow --no-create-home --home-dir /app \
       --shell /usr/sbin/nologin sellerflow
WORKDIR /app
COPY --from=builder --chown=sellerflow:sellerflow /app/.venv /app/.venv
# Compose 连接 PostgreSQL 时在启动 API 前执行版本化迁移; 独立 SQLite 容器仍沿用原 CMD.
COPY --chown=sellerflow:sellerflow alembic.ini ./
COPY --chown=sellerflow:sellerflow migrations ./migrations
USER sellerflow
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
# 当前审核工作台使用 uvicorn 启动 FastAPI 应用, 本地数据写入容器 /tmp 便于只读文件系统运行.
CMD ["uvicorn", "sellerflow.main:app", "--host", "0.0.0.0", "--port", "8000"]
