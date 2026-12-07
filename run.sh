#!/usr/bin/env bash
# WiFi_Fast 통합 실행 스크립트
#  - 프론트엔드를 빌드하고(--no-build 로 생략 가능)
#  - FastAPI 서버 하나로 API + 화면을 함께 띄운다
#  - 접속 주소를 화면에 출력한다
set -e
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

if [[ "$1" != "--no-build" ]]; then
  echo "▶ 프론트엔드 빌드 중..."
  (cd frontend && npm install --silent && npm run build --silent)
fi

IP=$(hostname -I | awk '{print $1}')
echo
echo "=============================================="
echo "  🛵 WiFi Fast 서버 실행"
echo "  같은 망의 PC에서 아래 주소로 접속하세요:"
echo "  http://$IP:$PORT"
echo "  저장 폴더: ${WIFI_FAST_STORAGE:-$(pwd)/storage}"
echo "=============================================="
echo

cd backend
exec uv run uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --http httptools --loop uvloop
