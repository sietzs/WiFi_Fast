"""FastAPI 앱 진입점. 라우터 등록과 프론트엔드 정적 파일 서빙을 담당한다."""
import shutil
import socket
import time

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import config, db, events
from app.routers import bundles, files, items, netcheck, remote, upload
from app.services import netinfo
from fastapi import Request


@asynccontextmanager
async def lifespan(_: FastAPI):
    """서버 시작 시 DB 테이블을 준비한다."""
    await db.init_db()
    yield


app = FastAPI(title="WiFi_Fast", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
app.include_router(upload.router)
app.include_router(files.router)
app.include_router(bundles.router)
app.include_router(items.router)
app.include_router(remote.router)
app.include_router(netcheck.router)


def get_lan_ip() -> str:
    """접속 안내용 LAN IP를 구한다. 외부로 나가는 경로의 자기 주소를 읽는 방식."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # 실제 패킷은 보내지 않음
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


@app.get("/api/events", include_in_schema=False)
async def sse():
    """실시간 알림 스트림. 브라우저의 EventSource 가 연결해 두고 변경 이벤트를 받는다."""
    return StreamingResponse(
        events.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/info")
def info(request: Request):
    """서버 IP, 저장 공간, 청크 크기, 그리고 접속한 쪽의 IP·같은 망 여부를 알려준다."""
    usage = shutil.disk_usage(config.STORAGE_DIR)
    c = netinfo.client_of(request)
    return {
        "ip": get_lan_ip(),
        "client_ip": c.ip,
        "same_subnet": c.same_subnet,
        "port": config.PORT,
        "chunk_size": config.CHUNK_SIZE,
        "disk_free": usage.free,
        "disk_total": usage.total,
        # 서버 시각(기록의 시각 문자열)의 UTC 대비 오프셋(초). 화면/CLI 가 보는 쪽 시간대로 바꿀 때 쓴다
        "tz_offset_sec": time.localtime().tm_gmtoff,
    }


# ---- 다른 서버용 CLI: curl -O http://서버:8282/api/cli.py ----
CLI_PATH = Path(__file__).resolve().parent.parent.parent / "cli" / "wifi_fast.py"


@app.get("/api/cli.py", include_in_schema=False)
async def cli_script():
    """리눅스 서버에서 내려받아 바로 쓰는 단일 파일 클라이언트."""
    return FileResponse(CLI_PATH, media_type="text/x-python", filename="wifi_fast.py")


# ---- 프론트엔드 정적 파일 서빙 (npm run build 결과) ----
FRONT_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if FRONT_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONT_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        """그 외 모든 경로는 React 앱(index.html)을 돌려준다."""
        target = FRONT_DIST / path
        if path and target.is_file():
            return FileResponse(target)
        return FileResponse(FRONT_DIST / "index.html")
