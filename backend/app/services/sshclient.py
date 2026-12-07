"""paramiko 로 원격 서버에 SSH/SFTP 접속한다. (블로킹 코드이므로 스레드에서 호출)

보안: 처음 접속할 때 서버의 호스트 키 지문을 기록하고, 이후 지문이 바뀌면 접속을 거부한다.
(중간자 공격 방지. 서버를 재설치했다면 접속 정보를 지우고 다시 등록한다.)
"""
import hashlib
import base64
import io
import os
from dataclasses import dataclass

import paramiko


class HostKeyChanged(Exception):
    """등록 때 확인한 호스트 키와 다른 키가 왔을 때."""


@dataclass
class HostInfo:
    host: str
    port: int
    username: str
    auth_type: str          # 'password' | 'key'
    password: str | None = None
    key_path: str | None = None
    key_text: str | None = None     # 붙여넣은 개인키 본문
    key_passphrase: str | None = None
    host_key: str | None = None     # 처음 접속 때 기록한 지문 (SHA256:...)


def _fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _load_pkey(h: HostInfo) -> paramiko.PKey:
    """파일 경로 또는 본문에서 개인키를 읽는다. 키 종류는 차례로 시도한다."""
    errors = []
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            if h.key_text:
                return cls.from_private_key(io.StringIO(h.key_text), password=h.key_passphrase)
            return cls.from_private_key_file(os.path.expanduser(h.key_path or ""), password=h.key_passphrase)
        except Exception as e:  # 형식이 안 맞으면 다음 종류로
            errors.append(str(e))
    raise ValueError("개인키를 읽을 수 없습니다: " + (errors[-1] if errors else ""))


def connect(h: HostInfo, timeout: float = 10) -> tuple[paramiko.SSHClient, str]:
    """접속하고 (클라이언트, 서버 호스트키 지문)을 돌려준다."""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # 지문은 아래에서 직접 대조한다
    kwargs = dict(hostname=h.host, port=h.port, username=h.username, timeout=timeout,
                  banner_timeout=timeout, auth_timeout=timeout,
                  allow_agent=False, look_for_keys=False)
    if h.auth_type == "key":
        kwargs["pkey"] = _load_pkey(h)
    else:
        kwargs["password"] = h.password or ""
    client.connect(**kwargs)
    tr = client.get_transport()
    fp = _fingerprint(tr.get_remote_server_key())
    if h.host_key and h.host_key != fp:
        client.close()
        raise HostKeyChanged(f"서버 호스트 키가 등록 때와 다릅니다 ({h.host_key} → {fp})")
    # 큰 파일 전송 속도를 위해 윈도우를 키운다
    tr.default_window_size = 64 * 1024 * 1024
    tr.packetizer.REKEY_BYTES = pow(2, 40)
    tr.packetizer.REKEY_PACKETS = pow(2, 40)
    return client, fp
