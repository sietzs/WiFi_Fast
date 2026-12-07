"""디스크 입출력 담당. 청크를 파일의 정확한 위치에 직접 쓴다."""
import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

import aiofiles

from app import config


def safe_name(name: str) -> str:
    """경로 문자를 제거해 디렉터리 탈출을 막는다."""
    name = os.path.basename(name).strip()
    name = re.sub(r"[\x00-\x1f/\\]", "_", name)
    return name or "unnamed"


def safe_relpath(rel: str) -> str:
    """폴더 안의 상대 경로를 안전하게 정리한다. '..' 와 절대 경로를 제거한다."""
    parts = []
    for p in rel.replace("\\", "/").split("/"):
        p = p.strip()
        if p in ("", ".", ".."):
            continue
        parts.append(re.sub(r"[\x00-\x1f]", "_", p))
    return "/".join(parts) or "unnamed"


def new_stored_name(name: str) -> str:
    """디스크용 고유 파일명. 사용자 파일명끼리 충돌해도 안전하다."""
    return f"{uuid.uuid4().hex}_{safe_name(name)}"


def path_of(stored_name: str) -> Path:
    return config.STORAGE_DIR / stored_name


def preallocate(stored_name: str, size: int) -> None:
    """최종 크기만큼 빈 파일을 미리 만든다. 이후 청크를 아무 순서로나 써도 된다."""
    p = path_of(stored_name)
    with open(p, "wb") as f:
        if size > 0:
            f.truncate(size)


async def write_chunk(stored_name: str, offset: int, data: bytes) -> None:
    """청크를 offset 위치에 쓴다. 파일을 열어 위치만 옮기므로 합치기 과정이 필요 없다."""
    async with aiofiles.open(path_of(stored_name), "r+b") as f:
        await f.seek(offset)
        await f.write(data)


async def save_stream(request, stored_name: str) -> tuple[int, str]:
    """요청 본문을 디스크에 스트리밍으로 쓴다. 메모리에는 수신 블록 하나만 올라간다.
    쓰면서 SHA-256 도 계산해 (바이트 수, 해시) 를 돌려준다. 받는 쪽이 무결성을 확인할 수 있다."""
    h = hashlib.sha256()
    n = 0
    async with aiofiles.open(path_of(stored_name), "wb") as f:
        async for block in request.stream():
            if block:
                await f.write(block)
                h.update(block)
                n += len(block)
    return n, h.hexdigest()


def remove(stored_name: str) -> None:
    """파일 삭제. 없으면 무시."""
    try:
        path_of(stored_name).unlink()
    except FileNotFoundError:
        pass


def free_space() -> int:
    """저장 폴더 디스크의 여유 바이트. statvfs 는 리눅스 전용이라 윈도우에서도 되는 shutil 을 쓴다."""
    return shutil.disk_usage(config.STORAGE_DIR).free
