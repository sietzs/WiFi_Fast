"""접속 비밀번호·개인키를 디스크에 평문으로 두지 않기 위한 암호화 도우미.

저장 폴더 안에 암호화 키 파일(0600)을 한 번 만들어 두고 Fernet 으로 암·복호화한다.
같은 서버 안의 키 파일이므로 '서버 계정을 장악당한 경우'는 막지 못하지만,
DB 파일만 새어 나가거나 화면/API 로 비밀번호가 노출되는 일은 막아 준다.
"""
import os

from cryptography.fernet import Fernet

from app import config

_KEY_FILE = config.STORAGE_DIR / ".wifi_fast_secret.key"
_fernet: Fernet | None = None


def _get() -> Fernet:
    global _fernet
    if _fernet is None:
        if not _KEY_FILE.exists():
            # 소유자만 읽고 쓸 수 있게 만든다
            fd = os.open(_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        _fernet = Fernet(_KEY_FILE.read_bytes().strip())
    return _fernet


def encrypt(text: str) -> str:
    return _get().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _get().decrypt(token.encode()).decode()
