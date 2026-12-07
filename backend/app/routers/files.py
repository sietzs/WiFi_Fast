"""파일 목록, Range 다운로드, 삭제 API."""
import re
from urllib.parse import quote

import aiofiles
import anyio
from fastapi import APIRouter, HTTPException, Request
from starlette.requests import ClientDisconnect
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel

from app import db, events
from app.routers.upload import unique_display_name
from app.services import netinfo, storage
import time

router = APIRouter(prefix="/api/files", tags=["files"])

# 다운로드 스트리밍 시 한 번에 읽는 크기
READ_SIZE = 4 * 1024 * 1024


@router.put("/upload", summary="파일 한 번에 올리기 (curl -T 용, 청크·세션 불필요)")
async def simple_upload(request: Request, name: str):
    """본문 전체를 그대로 저장한다. 예: curl -T big.bin "http://서버:8282/api/files/upload?name=big.bin"
    청크 업로드와 달리 이어받기는 없지만 호출이 한 번이다. 응답의 sha256 으로 무결성을 확인할 수 있다.
    같은 이름이 있으면 '이름 (1).ext' 로 번호가 붙는다."""
    c = netinfo.client_of(request)
    clean = storage.safe_name(name)
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and storage.free_space() < int(cl) + 1024 * 1024 * 1024:
        raise HTTPException(507, "서버 저장 공간이 부족합니다")
    stored = storage.new_stored_name(clean)
    t0 = time.monotonic()
    try:
        size, digest = await storage.save_stream(request, stored)
    except ClientDisconnect:
        # 업로드 도중 상대가 연결을 끊음: 반쯤 쓴 파일을 지우고 조용히 끝낸다
        storage.remove(stored)
        return Response(status_code=499)
    except BaseException as e:  # 디스크 오류 등: 반쯤 쓴 파일을 남기지 않는다
        storage.remove(stored)
        if isinstance(e, OSError):
            raise HTTPException(507, f"저장 실패: {e.strerror}") from e
        raise
    ms = int((time.monotonic() - t0) * 1000)
    async with db.connect() as conn:
        cur = await conn.execute("SELECT name FROM files WHERE bundle_id IS NULL")
        display = unique_display_name({r[0] for r in await cur.fetchall()}, clean)
        cur = await conn.execute(
            "INSERT INTO files (name, stored_name, size, uploader_ip, uploader_agent, upload_ms) "
            "VALUES (?,?,?,?,?,?)", (display, stored, size, c.ip, c.user_agent, ms))
        file_id = cur.lastrowid
        await conn.commit()
    await netinfo.log("upload_done", c, file_id=file_id, file_name=display, size=size,
                      bytes_=size, duration_ms=ms, detail="simple put")
    return {"id": file_id, "ref": f"f{file_id}", "name": display, "size": size, "sha256": digest}


@router.get("")
async def list_files():
    """완료된 파일 목록 (최신순)."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id, name, size, created_at, uploader_ip, uploader_agent, upload_ms "
            "FROM files WHERE bundle_id IS NULL ORDER BY id DESC"
        )
        rows = await cur.fetchall()
        # 파일별 다운로드 횟수
        cur = await conn.execute(
            "SELECT file_id, COUNT(*) FROM access_logs WHERE action='download' GROUP BY file_id"
        )
        dl = dict(await cur.fetchall())
    return [{"id": r[0], "name": r[1], "size": r[2], "created_at": r[3],
             "uploader_ip": r[4], "uploader_agent": r[5], "upload_ms": r[6],
             "downloads": dl.get(r[0], 0)} for r in rows]


@router.get("/logs")
async def logs(limit: int = 200):
    """최근 전송 기록 (완료·실패한 업로드/다운로드/원격 전송, 삭제)."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id, at, action, file_id, file_name, size, bytes, duration_ms, client_ip, "
            "same_subnet, user_agent, client_net, detail FROM access_logs "
            # 시작·재개 기록은 보여주지 않는다 (완료·실패 결과만 남긴다. 예전에 쌓인 시작 기록도 숨김)
            "WHERE action NOT IN ('upload_start','upload_resume','bundle_start') "
            "ORDER BY id DESC LIMIT ?",
            (min(limit, 2000),),
        )
        rows = await cur.fetchall()
    keys = ["id", "at", "action", "file_id", "file_name", "size", "bytes", "duration_ms",
            "client_ip", "same_subnet", "user_agent", "client_net", "detail"]
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        d["same_subnet"] = bool(d["same_subnet"])
        out.append(d)
    return out


async def _get_file(file_id: int):
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT name, stored_name, size FROM files WHERE id=?", (file_id,)
        )
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "파일 없음")
    return row


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """'bytes=start-end' 헤더를 (start, end) 로 바꾼다. 없으면 None."""
    if not header:
        return None
    m = re.match(r"bytes=(\d*)-(\d*)", header)
    if not m:
        return None
    start_s, end_s = m.groups()
    if start_s == "" and end_s == "":
        return None
    if start_s == "":  # 마지막 N바이트
        n = int(end_s)
        return max(0, size - n), size - 1
    start = int(start_s)
    end = int(end_s) if end_s else size - 1
    if start >= size:
        raise HTTPException(416, "Range 범위 초과")
    return start, min(end, size - 1)


class LogDelete(BaseModel):
    ids: list[int] = []     # 지울 기록 번호들
    all: bool = False       # true 면 전체 기록 삭제


@router.post("/logs/delete", summary="전송 기록 삭제 (선택 또는 전체)")
async def delete_logs(body: LogDelete):
    """access_logs 의 기록만 지운다. 보관함의 파일에는 영향이 없다."""
    async with db.connect() as conn:
        if body.all:
            cur = await conn.execute("DELETE FROM access_logs")
        elif body.ids:
            # SQLite 변수 개수 제한을 피하려고 나눠서 지운다
            deleted = 0
            for i in range(0, len(body.ids), 500):
                chunk = body.ids[i:i + 500]
                cur = await conn.execute(
                    f"DELETE FROM access_logs WHERE id IN ({','.join('?' * len(chunk))})", chunk)
                deleted += cur.rowcount
            await conn.commit()
            events.publish({"type": "logs"})
            return {"deleted": deleted}
        else:
            raise HTTPException(400, "삭제할 기록이 없습니다")
        await conn.commit()
        deleted = cur.rowcount
    events.publish({"type": "logs"})
    return {"deleted": deleted}


@router.api_route("/by-name/{name}/download", methods=["GET", "HEAD"])
async def download_by_name(name: str):
    """이름으로 받기. 같은 이름이 여럿이면 가장 최근 파일. curl -L 로 따라가면 된다."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id FROM files WHERE name=? AND bundle_id IS NULL ORDER BY id DESC LIMIT 1", (name,)
        )
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "그 이름의 파일이 없습니다")
    return RedirectResponse(f"/api/files/{row[0]}/download", status_code=307)


@router.api_route("/{file_id}/download", methods=["GET", "HEAD"])
async def download(file_id: int, request: Request):
    """Range 헤더를 지원하는 스트리밍 다운로드. 브라우저 이어받기 가능."""
    name, stored, size = await _get_file(file_id)
    c = netinfo.client_of(request)
    path = storage.path_of(stored)
    if not path.exists():
        raise HTTPException(410, "디스크에서 파일이 사라짐")

    rng = _parse_range(request.headers.get("range"), size)
    start, end = rng if rng else (0, size - 1)
    length = end - start + 1 if size > 0 else 0

    async def body():
        """start부터 end까지 READ_SIZE씩 읽어 보낸다. 메모리에 전체를 올리지 않는다.
        전송이 끝나거나 끊기면 실제 보낸 바이트와 시간을 로그에 남긴다."""
        t0 = time.monotonic()
        sent = 0
        try:
            async with aiofiles.open(path, "rb") as f:
                await f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = await f.read(min(READ_SIZE, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    sent += len(chunk)
                    yield chunk
        finally:
            ms = int((time.monotonic() - t0) * 1000)
            # 연결이 끊겨 취소된 상태에서도 기록은 반드시 남긴다
            with anyio.CancelScope(shield=True):
                await netinfo.log("download", c, file_id=file_id, file_name=name, size=size,
                                  bytes_=sent, duration_ms=ms,
                                  detail=f"range {start}-{end}" if rng else ("complete" if sent == length else "aborted"))

    headers = {
        "Content-Length": str(length),
        "Accept-Ranges": "bytes",
        # 한글 파일명도 깨지지 않도록 RFC 5987 형식 사용
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
    }
    status = 200
    if rng:
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        # 크기·파일명만 알려준다. 본문을 읽지 않으므로 로그도 남기지 않는다.
        return Response(status_code=status, headers=headers, media_type="application/octet-stream")
    return StreamingResponse(body(), status_code=status, headers=headers,
                             media_type="application/octet-stream")


@router.delete("/{file_id}")
async def delete_file(file_id: int, request: Request):
    """파일 삭제 (DB + 디스크)."""
    name, stored, size = await _get_file(file_id)
    async with db.connect() as conn:
        cur = await conn.execute("SELECT bundle_id FROM files WHERE id=?", (file_id,))
        (bid,) = await cur.fetchone()
    if bid is not None:
        raise HTTPException(409, "폴더 안의 파일은 폴더 단위로 삭제하세요")
    await netinfo.log("delete", netinfo.client_of(request), file_id=file_id, file_name=name, size=size)
    storage.remove(stored)
    async with db.connect() as conn:
        await conn.execute("DELETE FROM files WHERE id=?", (file_id,))
        await conn.commit()
    return {"ok": True}
