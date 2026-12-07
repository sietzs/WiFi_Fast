#!/usr/bin/env bash
# 개발용: 백엔드(8282, 자동 재시작) + Vite 개발 서버(5173, 핫리로드)를 동시에 띄운다
cd "$(dirname "$0")"
# 포트가 이미 쓰이고 있으면 다음 빈 포트를 찾는다 (최대 50개 시도)
pick_port() {
  local p=$1
  while (: </dev/tcp/127.0.0.1/$p) 2>/dev/null; do
    p=$((p + 1))
    [[ $p -gt $(( $1 + 50 )) ]] && { echo "빈 포트를 찾지 못함" >&2; exit 1; }
  done
  [[ $p != "$1" ]] && echo "⚠ 포트 $1 사용 중 → $p 사용" >&2
  echo "$p"
}
PORT=$(pick_port "${WIFI_FAST_PORT:-8282}")
export WIFI_FAST_PORT=$PORT
trap 'kill 0' EXIT
(cd backend && uv run uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --reload) &
(cd frontend && npm run dev) &
wait
