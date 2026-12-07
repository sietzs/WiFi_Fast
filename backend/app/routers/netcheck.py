"""내 연결 정보와 속도 측정 API.

- GET  /api/netcheck/info      : 서버가 본 내 연결 정보(IP, 같은 망, MAC, 서버 랜카드 종류·속도)
- GET  /api/netcheck/ping      : 왕복 지연 측정용 (아주 작은 응답)
- GET  /api/netcheck/download  : 다운로드 속도 측정용 (0 으로 채운 데이터를 스트리밍)
- POST /api/netcheck/upload    : 업로드 속도 측정용 (받은 본문은 버린다)
"""
import json
import re
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse

from app.services import netinfo

router = APIRouter(prefix="/api/netcheck", tags=["netcheck"])

_NOCACHE = {"Cache-Control": "no-store"}
CHUNK = 1024 * 1024
MAX_MB = 256


def _client_mac(ip: str) -> str | None:
    """같은 망 장비의 MAC 주소를 서버의 이웃 테이블(ARP)에서 읽는다. 다른 망이면 없다."""
    if not re.fullmatch(r"[0-9.]+", ip) or ip == "127.0.0.1":
        return None
    try:
        out = subprocess.run(["ip", "neigh", "show", ip], capture_output=True, text=True, timeout=2).stdout
        m = re.search(r"lladdr\s+([0-9a-f:]{17})", out)
        return m.group(1) if m else None
    except Exception:
        return None


def _server_nic() -> dict:
    """서버의 LAN 인터페이스 이름, 유선/무선, 링크 속도(Mbps)."""
    try:
        ip = netinfo.server_ip()
        out = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=2).stdout
        for iface in json.loads(out):
            if any(a.get("local") == ip for a in iface.get("addr_info", [])):
                name = iface["ifname"]
                base = Path("/sys/class/net") / name
                wireless = (base / "wireless").exists()
                speed = None
                try:
                    v = int((base / "speed").read_text().strip())
                    speed = v if v > 0 else None
                except (OSError, ValueError):
                    pass
                return {"name": name, "wireless": wireless, "speed_mbps": speed}
    except Exception:
        pass
    return {"name": None, "wireless": None, "speed_mbps": None}


@router.get("/info")
def info(request: Request):
    c = netinfo.client_of(request)
    subnet = netinfo.server_subnet()
    return {
        "client_ip": c.ip,
        "client_mac": _client_mac(c.ip),
        "same_subnet": c.same_subnet,
        "server_ip": netinfo.server_ip(),
        "subnet": str(subnet) if subnet else None,
        "server_nic": _server_nic(),
        "user_agent": c.user_agent,
        "client_net": c.net,
    }


@router.get("/ping")
def ping():
    return Response(content=str(time.time()), headers=_NOCACHE)


@router.get("/download")
def download(mb: int = Query(32, ge=1, le=MAX_MB)):
    """mb MB 의 0 데이터를 보낸다. 디스크를 읽지 않으므로 서버 쪽 병목 없이 네트워크만 잰다."""
    block = bytes(CHUNK)

    def gen():
        for _ in range(mb):
            yield block

    return StreamingResponse(gen(), media_type="application/octet-stream",
                             headers={**_NOCACHE, "Content-Length": str(mb * CHUNK)})


@router.post("/upload")
async def upload(request: Request):
    """본문을 읽어서 버린다. 받은 바이트 수와 걸린 시간을 알려 준다."""
    t0 = time.perf_counter()
    n = 0
    async for chunk in request.stream():
        n += len(chunk)
    return {"bytes": n, "ms": round((time.perf_counter() - t0) * 1000)}
