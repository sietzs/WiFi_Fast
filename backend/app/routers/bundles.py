"""폴더 API: 만들기 → (파일 업로드) → 완료, 목록, zip 스트리밍 다운로드, 삭제."""
import asyncio
import queue
import threading
import time
import zipfile
from datetime import datetime

import anyio
from fastapi import APIRouter, HTTPException, Request
from starlette.requests import ClientDisconnect
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel
from urllib.parse import quote

from app import db
from app.routers.upload import unique_display_name
from app.services import netinfo, storage

router = APIRouter(prefix="/api/bundles", tags=["bundles"])

# zip 으로 묶을 때 한 번에 읽는 크기와, 스레드-비동기 사이 대기열 길이(역압 조절)
ZIP_READ_SIZE = 1024 * 1024
ZIP_QUEUE_LEN = 16


class BundleInit(BaseModel):
    name: str
    file_count: int
    total_size: int


@router.post("/init")
async def init_bundle(req: BundleInit, request: Request):
    """폴더를 만든다. 이름·파일 수·총 크기가 같은 미완료 폴더가 있으면 재사용(이어받기)."""
    c = netinfo.client_of(request)
    name = storage.safe_name(req.name)
    if req.file_count < 1 or req.total_size < 0:
        raise HTTPException(400, "잘못된 폴더 정보")
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id FROM bundles WHERE orig_name=? AND file_count=? AND total_size=? "
            "AND completed=0 ORDER BY id DESC LIMIT 1",
            (name, req.file_count, req.total_size),
        )
        row = await cur.fetchone()
        if row:
            return {"bundle_id": row[0], "resumed": True}
        if storage.free_space() < req.total_size + 1024 * 1024 * 1024:
            raise HTTPException(507, "서버 저장 공간이 부족합니다")
        cur = await conn.execute(
            "INSERT INTO bundles (name, orig_name, file_count, total_size, uploader_ip, uploader_agent) "
            "VALUES (?,?,?,?,?,?)",
            (name, name, req.file_count, req.total_size, c.ip, c.user_agent),
        )
        await conn.commit()
        bundle_id = cur.lastrowid
    return {"bundle_id": bundle_id, "resumed": False}


@router.put("/{bundle_id}/upload", summary="폴더 안에 파일 한 번에 올리기 (curl -T 용)")
async def bundle_member_upload(bundle_id: int, request: Request, rel_path: str):
    """미완료 폴더에 파일 하나를 올린다. rel_path 는 폴더 안 상대 경로(예: sub/a.bin).
    같은 rel_path 를 다시 올리면 덮어쓰므로 실패 시 그대로 재시도하면 된다.
    모두 올린 뒤 POST /api/bundles/{id}/complete 로 마무리한다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute("SELECT completed FROM bundles WHERE id=?", (bundle_id,))
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "폴더 없음")
    if row[0]:
        raise HTTPException(409, "이미 완료된 폴더")
    rel = storage.safe_relpath(rel_path)
    base = rel.rsplit("/", 1)[-1]
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and storage.free_space() < int(cl) + 1024 * 1024 * 1024:
        raise HTTPException(507, "서버 저장 공간이 부족합니다")
    stored = storage.new_stored_name(base)
    t0 = time.monotonic()
    try:
        size, digest = await storage.save_stream(request, stored)
    except ClientDisconnect:
        storage.remove(stored)
        return Response(status_code=499)
    except BaseException as e:
        storage.remove(stored)
        if isinstance(e, OSError):
            raise HTTPException(507, f"저장 실패: {e.strerror}") from e
        raise
    ms = int((time.monotonic() - t0) * 1000)
    async with db.connect() as conn:
        # 같은 경로가 이미 있으면 교체 (재시도를 안전하게 만든다)
        cur = await conn.execute(
            "SELECT id, stored_name FROM files WHERE bundle_id=? AND rel_path=?", (bundle_id, rel))
        for old_id, old_stored in await cur.fetchall():
            storage.remove(old_stored)
            await conn.execute("DELETE FROM files WHERE id=?", (old_id,))
        cur = await conn.execute(
            "INSERT INTO files (name, stored_name, size, uploader_ip, uploader_agent, upload_ms, "
            "bundle_id, rel_path) VALUES (?,?,?,?,?,?,?,?)",
            (base, stored, size, c.ip, c.user_agent, ms, bundle_id, rel))
        file_id = cur.lastrowid
        await conn.commit()
    return {"id": file_id, "ref": f"f{file_id}", "rel_path": rel, "size": size, "sha256": digest}


@router.post("/{bundle_id}/complete")
async def complete_bundle(bundle_id: int, request: Request):
    """폴더 안의 파일이 전부 도착했는지 확인하고 보관함에 공개한다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT orig_name, file_count, total_size, completed, created_at FROM bundles WHERE id=?",
            (bundle_id,),
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "폴더 없음")
        orig, file_count, total_size, completed, created_at = row
        if completed:
            raise HTTPException(409, "이미 완료된 폴더")
        cur = await conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0) FROM files WHERE bundle_id=?", (bundle_id,)
        )
        count, size_sum = await cur.fetchone()
        if count != file_count or size_sum != total_size:
            raise HTTPException(400, f"파일 누락: {count}/{file_count}")
        cur = await conn.execute("SELECT name FROM bundles WHERE completed=1")
        existing = {r[0] for r in await cur.fetchall()}
        display = unique_display_name(existing, orig)
        try:
            ms = int((datetime.now() - datetime.fromisoformat(created_at)).total_seconds() * 1000)
        except ValueError:
            ms = None
        await conn.execute(
            "UPDATE bundles SET completed=1, name=?, upload_ms=? WHERE id=?",
            (display, ms, bundle_id),
        )
        await conn.commit()
    await netinfo.log("bundle_done", c, file_id=bundle_id, file_name=display,
                      size=total_size, bytes_=total_size, duration_ms=ms,
                      detail=f"{file_count} files")
    return {"id": bundle_id, "name": display, "file_count": file_count, "total_size": total_size}


@router.get("")
async def list_bundles():
    """완료된 폴더 목록. 각 폴더에 든 파일 목록도 함께 준다."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id, name, file_count, total_size, created_at, uploader_ip, uploader_agent, upload_ms "
            "FROM bundles WHERE completed=1 ORDER BY id DESC"
        )
        rows = await cur.fetchall()
        cur = await conn.execute(
            "SELECT id, bundle_id, name, rel_path, size FROM files "
            "WHERE bundle_id IN (SELECT id FROM bundles WHERE completed=1) ORDER BY rel_path"
        )
        files: dict[int, list] = {}
        for fid, bid, fname, rel, size in await cur.fetchall():
            files.setdefault(bid, []).append({"id": fid, "name": fname, "rel_path": rel, "size": size})
        cur = await conn.execute(
            "SELECT file_id, COUNT(*) FROM access_logs WHERE action='bundle_download' GROUP BY file_id"
        )
        dl = dict(await cur.fetchall())
    return [
        {"id": r[0], "name": r[1], "file_count": r[2], "total_size": r[3], "created_at": r[4],
         "uploader_ip": r[5], "uploader_agent": r[6], "upload_ms": r[7],
         "downloads": dl.get(r[0], 0), "files": files.get(r[0], [])}
        for r in rows
    ]


def _zip_worker(items, top: str, q: "queue.Queue", cancel: threading.Event) -> None:
    """별도 스레드에서 zip 을 만들어 대기열에 흘려보낸다.
    압축하지 않고(ZIP_STORED) 묶기만 하므로 CPU 부담이 거의 없다.
    출력이 순차 스트림이라 파일마다 데이터 디스크립터를 쓰고, 2GB 이상은 zip64 로 처리된다."""

    def put(item) -> None:
        # 대기열이 가득 차면 기다린다(역압). 취소되면 즉시 중단.
        while True:
            if cancel.is_set():
                raise BrokenPipeError("다운로드 취소")
            try:
                q.put(item, timeout=0.5)
                return
            except queue.Full:
                continue

    class Sink:
        """zipfile 이 쓰는 바이트를 대기열로 넘기는 쓰기 전용 객체 (seek 불가)."""
        def write(self, b):
            if b:
                put(bytes(b))
            return len(b)

        def flush(self):
            pass

    try:
        with zipfile.ZipFile(Sink(), "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for path, arc, size, mtime in items:
                zi = zipfile.ZipInfo(f"{top}/{arc}", date_time=time.localtime(max(mtime, 315532800))[:6])
                zi.compress_type = zipfile.ZIP_STORED
                zi.file_size = size  # 크기를 알려줘야 zip64 필요 여부를 올바로 판단한다
                with open(path, "rb") as src, zf.open(zi, "w") as dst:
                    while True:
                        buf = src.read(ZIP_READ_SIZE)
                        if not buf:
                            break
                        dst.write(buf)
        put(None)  # 정상 종료 표시
    except BaseException as e:  # noqa: BLE001
        try:
            q.put_nowait(e if not isinstance(e, BrokenPipeError) else None)
        except queue.Full:
            pass


@router.api_route("/by-name/{name}/download", methods=["GET", "HEAD"])
async def download_bundle_by_name(name: str):
    """이름으로 받기. 같은 이름이 여럿이면 가장 최근 폴더. curl -L 로 따라가면 된다."""
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT id FROM bundles WHERE name=? AND completed=1 ORDER BY id DESC LIMIT 1", (name,)
        )
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "그 이름의 폴더가 없습니다")
    return RedirectResponse(f"/api/bundles/{row[0]}/download", status_code=307)


@router.get("/{bundle_id}/download")
async def download_bundle(bundle_id: int, request: Request):
    """폴더를 zip 하나로 스트리밍한다. 서버에 임시 파일을 만들지 않는다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT name, completed, total_size FROM bundles WHERE id=?", (bundle_id,)
        )
        row = await cur.fetchone()
        if not row or not row[1]:
            raise HTTPException(404, "폴더 없음")
        name, _, total_size = row
        cur = await conn.execute(
            "SELECT stored_name, rel_path, size FROM files WHERE bundle_id=? ORDER BY rel_path",
            (bundle_id,),
        )
        rows = await cur.fetchall()

    items = []
    for stored, rel, size in rows:
        p = storage.path_of(stored)
        if not p.exists():
            raise HTTPException(410, f"디스크에서 파일이 사라짐: {rel}")
        items.append((p, rel, size, p.stat().st_mtime))

    q: "queue.Queue" = queue.Queue(maxsize=ZIP_QUEUE_LEN)
    cancel = threading.Event()
    top = storage.safe_name(name)
    threading.Thread(target=_zip_worker, args=(items, top, q, cancel), daemon=True).start()

    def _get():
        try:
            return q.get(timeout=1)
        except queue.Empty:
            return b""  # 대기 중 신호(빈 바이트) → 루프에서 취소 여부 확인

    async def body():
        loop = asyncio.get_running_loop()
        t0 = time.monotonic()
        sent = 0
        finished = False
        try:
            while True:
                item = await loop.run_in_executor(None, _get)
                if item is None:
                    finished = True
                    break
                if isinstance(item, BaseException):
                    break
                if item == b"":
                    continue
                sent += len(item)
                yield item
        finally:
            cancel.set()  # 작업 스레드를 멈춘다 (취소·완료 모두)
            ms = int((time.monotonic() - t0) * 1000)
            # 연결이 끊겨 취소된 상태에서도 기록은 반드시 남긴다
            with anyio.CancelScope(shield=True):
                await netinfo.log("bundle_download", c, file_id=bundle_id, file_name=name,
                                  size=total_size, bytes_=sent, duration_ms=ms,
                                  detail="zip complete" if finished else "zip aborted")

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.zip",
        "Cache-Control": "no-store",
    }
    return StreamingResponse(body(), media_type="application/zip", headers=headers)


@router.delete("/{bundle_id}")
async def delete_bundle(bundle_id: int, request: Request):
    """폴더와 안의 파일을 모두 삭제한다."""
    c = netinfo.client_of(request)
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT name, total_size FROM bundles WHERE id=?", (bundle_id,)
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(404, "폴더 없음")
        cur = await conn.execute("SELECT stored_name FROM files WHERE bundle_id=?", (bundle_id,))
        for (stored,) in await cur.fetchall():
            storage.remove(stored)
        # 같은 폴더의 미완료 세션 임시 파일도 정리
        cur = await conn.execute(
            "SELECT id, stored_name FROM upload_sessions WHERE bundle_id=? AND completed=0",
            (bundle_id,),
        )
        for sid, stored in await cur.fetchall():
            storage.remove(stored)
            await conn.execute("DELETE FROM received_chunks WHERE session_id=?", (sid,))
        await conn.execute("DELETE FROM upload_sessions WHERE bundle_id=?", (bundle_id,))
        await conn.execute("DELETE FROM files WHERE bundle_id=?", (bundle_id,))
        await conn.execute("DELETE FROM bundles WHERE id=?", (bundle_id,))
        await conn.commit()
    await netinfo.log("bundle_delete", c, file_id=bundle_id, file_name=row[0], size=row[1])
    return {"ok": True}
