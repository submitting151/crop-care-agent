#!/usr/bin/env bash
set -eu
if [ ! -f frontend/dist/index.html ]; then
  echo '前端尚未构建。请先运行 npm ci --prefix frontend && npm run build --prefix frontend。' >&2
  exit 1
fi
nohup python -m uvicorn preview:app --host 127.0.0.1 --port 8080 > /tmp/crop-care-preview.log 2>&1 < /dev/null &
