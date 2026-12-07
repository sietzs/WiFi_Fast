"""요청에서 접속자 정보(IP, 같은 망 여부, 브라우저, 회선)를 뽑고 로그를 남긴다."""
import ipaddress
import socket
from dataclasses import dataclass

from fastapi import Request

from app import db, events


def server_ip() -> str:
    """서버의 LAN IP."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def server_subnet() -> ipaddress.IPv4Network | None:
    """서버 LAN 인터페이스의 서브넷(/24 가정이 아니라 실제 prefix)을 구한다."""
    try:
        import subprocess, json
        out = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=2).stdout
        ip = server_ip()
        for iface in json.loads(out):
            for a in iface.get("addr_info", []):
                if a.get("local") == ip:
                    return ipaddress.ip_network(f"{ip}/{a['prefixlen']}", strict=False)
    except Exception:
        pass
    return None


_SUBNET = None


def is_same_subnet(client_ip: str) -> bool:
    """접속 IP가 서버와 같은 서브넷이면 True → 같은 와이파이/스위치 안에서 고속 전송."""
    global _SUBNET
    if _SUBNET is None:
        _SUBNET = server_subnet() or ipaddress.ip_network(f"{server_ip()}/24", strict=False)
    try:
        return ipaddress.ip_address(client_ip) in _SUBNET or client_ip == "127.0.0.1"
    except ValueError:
        return False


@dataclass
class Client:
    ip: str
    same_subnet: bool
    user_agent: str
    net: str  # 브라우저가 X-Client-Net 헤더로 보낸 회선 정보 (예: "4g 10Mbps rtt50")


def client_of(request: Request) -> Client:
    ip = request.client.host if request.client else "?"
    return Client(
        ip=ip,
        same_subnet=is_same_subnet(ip),
        user_agent=request.headers.get("user-agent", "")[:300],
        net=request.headers.get("x-client-net", "")[:100],
    )


async def log(action: str, c: Client, *, file_id=None, file_name=None, size=None,
              bytes_=None, duration_ms=None, detail=None) -> None:
    """access_logs 에 한 줄 남긴다."""
    async with db.connect() as conn:
        await conn.execute(
            "INSERT INTO access_logs (action, file_id, file_name, size, bytes, duration_ms, "
            "client_ip, same_subnet, user_agent, client_net, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (action, file_id, file_name, size, bytes_, duration_ms,
             c.ip, int(c.same_subnet), c.user_agent, c.net, detail),
        )
        await conn.commit()
    # 보관함·기록이 바뀌었음을 접속 중인 모든 화면에 알린다
    events.publish({"action": action, "file_name": file_name})
