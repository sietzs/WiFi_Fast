"""업로드 API: 세션 시작 → 청크 PUT → 완료. 폴더 안의 파일도 같은 흐름을 쓴다."""
import os
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import config, db
from app.services import netinfo, storage

router = APIRouter(prefix="/api/upload", tags=["upload"])


class InitRequest(BaseModel):
    name: str
    size: int
    bundle_id: int | None = None  # 폴더 안의 파일이면 폴더 번호
    rel_path: str | None = None   # 폴더 안에서의 상대 경로 (예: sub/a.safetensors)


def unique_display_name(existing: set[str], name: str) -> str:
    """같은 이름이 이미 있으면 'name (1).ext' 식으로 번호를 붙인다."""
    if name not in existing:
        return name
    stem, ext = os.path.splitext(name)
    n = 1
    while f"{stem} ({n}){ext}" in existing:
        n += 1
    return f"{stem} ({n}){ext}"


@router.post("/init")
async def init_upload(req: InitRequest, request: Request):
    """업로드 세션을 만든다. 같은 이름·크기의 미완료 세션이 있으면 그것을 돌려줘 이어받기한다.
    폴더 안의 파일은 (폴더 번호, 상대 경로, 크기)로 같은 파일인지 판단한다."""
    c = netinfo.client_of(request)
    if req.size < 0:
        raise HTTPException(400, "잘못된 파일 크기")
    name = storage.safe_name(req.name)
    bundle_id = req.bundle_id
    rel = None
    if bundle_id is not None:
        rel = storage.safe_relpath(req.rel_path or req.name)
        name = rel.rsplit("/", 1)[-1]

    async with db.connect() as conn:
        if bundle_id is not None:
            cur = await conn.execute("SELECT completed FROM bundles WHERE id=?", (bundle_id,))
            b = await cur.fetchone()
            if not b:
                raise HTTPException(404, "폴더 없음")
            if b[0]:
                raise HTTPException(409, "이미 완료된 폴더")
            # 이미 올라간 파일이면 건너뛰게 알려준다 (이어받기 시 중복 업로드 방지)
            cur = await conn.execute(
                "SELECT id FROM files WHERE bundle_id=? AND rel_path=? AND size=?",
                (bundle_id, rel, req.size),
            )
            if await cur.fetchone():
                return {"upload_id": "", "chunk_size": config.CHUNK_SIZE, "total_chunks": 0,
                        "received": [], "resumed": True, "done": True}
            cur = await conn.execute(
                "SELECT id, chunk_size, total_chunks FROM upload_sessions "
                "WHERE bundle_id=? AND rel_path=? AND size=? AND completed=0 "
                "ORDER BY created_at DESC LIMIT 1",
                (bundle_id, rel, req.size),
            )
        else:
            cur = await conn.execute(
                "SELECT id, chunk_size, total_chunks FROM upload_sessions "
                "WHERE name=? AND size=? AND completed=0 AND bundle_id IS NULL "
                "ORDER BY created_at DESC LIMIT 1",
                (name, req.size),
            )
        row = await cur.fetchone()
        if row:
            cur = await conn.execute(
                "SELECT chunk_index FROM received_chunks WHERE session_id=?", (row[0],)
            )
            received = [r[0] for r in await cur.fetchall()]
            return {"upload_id": row[0], "chunk_size": row[1], "total_chunks": row[2],
                    "received": received, "resumed": True, "done": False}

        # 새 세션: 디스크 여유 확인
        if storage.free_space() < req.size + 1024 * 1024 * 1024:  # 1GB 여유 남김
            raise HTTPException(507, "서버 저장 공간이 부족합니다")

        chunk_size = config.CHUNK_SIZE
        total = max(1, -(-req.size // chunk_size))  # 올림 나눗셈
        upload_id = uuid.uuid4().hex
        stored = storage.new_stored_name(name)
        storage.preallocate(stored, req.size)
        await conn.execute(
            "INSERT INTO upload_sessions (id, name, stored_name, size, chunk_size, total_chunks, "
            "client_ip, user_agent, client_net, bundle_id, rel_path) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (upload_id, name, stored, req.size, chunk_size, total,
             c.ip, c.user_agent, c.net, bundle_id, rel),
        )
        await conn.commit()
    return {"upload_id": upload_id, "chunk_size": chunk_size, "total_chunks": total,
            "received": [], "resumed": False, "done": False}


@router.get("/{upload_id}/status")
async def status(upload_id: str):
    """받은 청크 번호 목록을 돌려준다."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT total_chunks, completed FROM upload_sessions WHERE id=?", (upload_id,)
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "세션 없음")
        cur = await conn.execute(
            "SELECT chunk_index FROM received_chunks WHERE session_id=?", (upload_id,)
        )
        received = [r[0] for r in await cur.fetchall()]
    return {"total_chunks": row[0], "received": received, "completed": bool(row[1])}


@router.put("/{upload_id}/chunk/{index}")
async def put_chunk(upload_id: str, index: int, request: Request):
    """청크 본문을 받아 파일의 index*chunk_size 위치에 쓴다."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT stored_name, size, chunk_size, total_chunks, completed "
            "FROM upload_sessions WHERE id=?",
            (upload_id,),
        )
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "세션 없음")
    stored, size, chunk_size, total, completed = row
    if completed:
        raise HTTPException(409, "이미 완료된 업로드")
    if index < 0 or index >= total:
        raise HTTPException(400, "청크 번호 범위 초과")

    # 요청 본문을 스트리밍으로 모아 메모리 사용을 청크 하나 크기로 제한
    data = bytearray()
    async for part in request.stream():
        data += part

    expected = min(chunk_size, size - index * chunk_size)
    if len(data) != expected:
        raise HTTPException(400, f"청크 크기 불일치: 기대 {expected}, 받음 {len(data)}")

    await storage.write_chunk(stored, index * chunk_size, bytes(data))

    async with db.connect() as conn:
        await conn.execute(
            "INSERT OR IGNORE INTO received_chunks (session_id, chunk_index) VALUES (?,?)",
            (upload_id, index),
        )
        await conn.commit()
    return {"ok": True, "index": index}


@router.post("/{upload_id}/complete")
async def complete(upload_id: str, request: Request):
    """모든 청크가 도착했는지 확인하고 파일 목록에 등록한다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT name, stored_name, size, total_chunks, completed, created_at, "
            "client_ip, user_agent, bundle_id, rel_path FROM upload_sessions WHERE id=?",
            (upload_id,),
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "세션 없음")
        (name, stored, size, total, completed, created_at,
         s_ip, s_agent, bundle_id, rel_path) = row
        if completed:
            raise HTTPException(409, "이미 완료된 업로드")

        # 업로드 소요 시간 (세션 생성 → 완료)
        try:
            upload_ms = int((datetime.now() - datetime.fromisoformat(created_at)).total_seconds() * 1000)
        except ValueError:
            upload_ms = None

        cur = await conn.execute(
            "SELECT COUNT(*) FROM received_chunks WHERE session_id=?", (upload_id,)
        )
        (count,) = await cur.fetchone()
        if count != total:
            raise HTTPException(400, f"청크 누락: {count}/{total}")

        if bundle_id is None:
            # 단일 파일: 표시 이름 중복 처리 (폴더 안의 파일은 제외하고 비교)
            cur = await conn.execute("SELECT name FROM files WHERE bundle_id IS NULL")
            existing = {r[0] for r in await cur.fetchall()}
            display = unique_display_name(existing, name)
        else:
            display = name  # 폴더 안에서는 상대 경로가 곧 식별자

        cur = await conn.execute(
            "INSERT INTO files (name, stored_name, size, uploader_ip, uploader_agent, upload_ms, "
            "bundle_id, rel_path) VALUES (?,?,?,?,?,?,?,?)",
            (display, stored, size, s_ip or c.ip, s_agent or c.user_agent, upload_ms,
             bundle_id, rel_path),
        )
        file_id = cur.lastrowid
        await conn.execute("UPDATE upload_sessions SET completed=1 WHERE id=?", (upload_id,))
        await conn.execute("DELETE FROM received_chunks WHERE session_id=?", (upload_id,))
        await conn.commit()
    if bundle_id is None:
        await netinfo.log("upload_done", c, file_id=file_id, file_name=display, size=size,
                          bytes_=size, duration_ms=upload_ms)
    return {"id": file_id, "name": display, "size": size}


@router.delete("/{upload_id}")
async def cancel(upload_id: str, request: Request):
    """진행 중인 업로드를 취소하고 임시 파일을 지운다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT stored_name, completed, name, size FROM upload_sessions WHERE id=?", (upload_id,)
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "세션 없음")
        if row[1]:
            raise HTTPException(409, "완료된 업로드는 파일 삭제 API를 사용하세요")
        await netinfo.log("upload_cancel", c, file_name=row[2], size=row[3])
        storage.remove(row[0])
        await conn.execute("DELETE FROM received_chunks WHERE session_id=?", (upload_id,))
        await conn.execute("DELETE FROM upload_sessions WHERE id=?", (upload_id,))
        await conn.commit()
    return {"ok": True}
