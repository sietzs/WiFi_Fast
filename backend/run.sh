#!/usr/bin/env bash
# 백엔드 개발 서버 실행 스크립트. 접속 주소를 화면에 출력한다.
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
IP=$(hostname -I | awk '{print $1}')
echo "접속 주소: http://$IP:$PORT"
exec uv run uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --reload
