#!/usr/bin/env bash
# 准备 Django 数据库和静态文件后启动 TinyKB，任一步失败立即退出。
set -euo pipefail

# 从任意工作目录启动时，都使用项目根目录下的 manage.py 和配置。
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-settings.production}"

# 所有进程共用一个 Python 环境，兼容 Linux、macOS 和 Windows Git Bash。
if [[ -z "${PYTHON_BIN:-}" ]]; then
    if [[ -x .venv/bin/python ]]; then
        PYTHON_BIN=.venv/bin/python
    elif [[ -x .venv/Scripts/python.exe ]]; then
        PYTHON_BIN=.venv/Scripts/python.exe
    elif command -v python3 >/dev/null; then
        PYTHON_BIN=python3
    else
        PYTHON_BIN=python
    fi
fi

# Django 使用大写日志级别，Uvicorn 接收小写参数。未指定时保留 Django 的环境文件配置。
if [[ -n "${LOG_LEVEL:-}" ]]; then
    LOG_LEVEL=$(printf '%s' "$LOG_LEVEL" | tr '[:lower:]' '[:upper:]')
    export LOG_LEVEL
fi
log_level=$(printf '%s' "${LOG_LEVEL:-INFO}" | tr '[:upper:]' '[:lower:]')

# Worker 和 Beat 作为独立服务运行，避免每个 Web 实例都创建定时任务。
case "${1:-web}" in
    worker)
        exec "$PYTHON_BIN" -m celery -A tinykb worker --pool=solo --loglevel="$log_level"
        ;;
    beat)
        exec "$PYTHON_BIN" -m celery -A tinykb beat --loglevel="$log_level"
        ;;
    web) ;;
    *)
        echo "用法: bash bin/start.sh [web|worker|beat]" >&2
        exit 2
        ;;
esac

echo "应用 Django 数据库迁移"
"$PYTHON_BIN" manage.py migrate --noinput

echo "收集 Django 和 WebUI 静态文件"
"$PYTHON_BIN" manage.py collectstatic --noinput

# 迁移和收集在主进程执行一次。开发热重载和多进程模式互斥。
if [[ "${RELOAD:-false}" == true ]]; then
    options=(--reload --workers 1)
else
    options=(--workers "${UVICORN_WORKERS:-1}")
fi

echo "启动 TinyKB"
exec "$PYTHON_BIN" -m uvicorn tinykb.asgi:application \
    --host "${HOST:-0.0.0.0}" \
    --port "${PORT:-8000}" \
    --loop asyncio \
    --log-level "$log_level" \
    "${options[@]}"
