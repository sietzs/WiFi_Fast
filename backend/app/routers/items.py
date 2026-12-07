"""통합 조회 API: 보관함의 파일과 폴더를 하나의 목록·하나의 번호 체계(f12, b3)로 다룬다.

스크립트에서 쓰기 쉽도록 만든 얇은 층이며, 실제 전송은 기존 다운로드 API 로 넘긴다.
"""
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse

from app import db

router = APIRouter(prefix="/api/items", tags=["items"])

REF = re.compile(r"^([fb])(\d+)$")


def _parse(ref: str) -> tuple[str, int]:
    m = REF.match(ref)
    if not m:
        raise HTTPException(400, "번호 형식이 잘못되었습니다. 파일은 f12, 폴더는 b3 처럼 씁니다")
    return ("file" if m.group(1) == "f" else "bundle"), int(m.group(2))


def _download_url(kind: str, id_: int) -> str:
    return f"/api/{'files' if kind == 'file' else 'bundles'}/{id_}/download"


@router.get("", summary="보관함 통합 목록 (파일 + 폴더, 최신순)")
async def list_items(kind: str | None = None, q: str | None = None, limit: int = 200):
    """kind=file|bundle 로 거르고, q 로 이름을 검색한다. 각 항목의 download_url 로 바로 받을 수 있다."""
    async with db.connect() as conn:
        items = []
        if kind in (None, "file"):
            cur = await conn.execute(
                "SELECT id, name, size, created_at, uploader_ip FROM files WHERE bundle_id IS NULL"
            )
            for r in await cur.fetchall():
                items.append({"kind": "file", "id": r[0], "ref": f"f{r[0]}", "name": r[1],
                              "size": r[2], "file_count": 1, "created_at": r[3], "uploader_ip": r[4]})
        if kind in (None, "bundle"):
            cur = await conn.execute(
                "SELECT id, name, total_size, file_count, created_at, uploader_ip "
                "FROM bundles WHERE completed=1"
            )
            for r in await cur.fetchall():
                items.append({"kind": "bundle", "id": r[0], "ref": f"b{r[0]}", "name": r[1],
                              "size": r[2], "file_count": r[3], "created_at": r[4], "uploader_ip": r[5]})
        cur = await conn.execute(
            "SELECT action, file_id, COUNT(*) FROM access_logs "
            "WHERE action IN ('download','bundle_download') GROUP BY action, file_id"
        )
        dl = {("file" if a == "download" else "bundle", fid): n for a, fid, n in await cur.fetchall()}
    if q:
        items = [i for i in items if q.lower() in i["name"].lower()]
    items.sort(key=lambda i: (i["created_at"], i["id"]), reverse=True)
    for i in items:
        i["downloads"] = dl.get((i["kind"], i["id"]), 0)
        i["download_url"] = _download_url(i["kind"], i["id"])
        i["detail_url"] = f"/api/items/{i['ref']}"
    return items[: max(1, min(limit, 1000))]


@router.get("/{ref}", summary="항목 상세 (폴더이면 안의 파일 목록 포함)")
async def item_detail(ref: str):
    kind, id_ = _parse(ref)
    async with db.connect() as conn:
        if kind == "file":
            cur = await conn.execute(
                "SELECT id, name, size, created_at, uploader_ip, uploader_agent, upload_ms, "
                "bundle_id, rel_path FROM files WHERE id=?", (id_,))
            r = await cur.fetchone()
            if not r:
                raise HTTPException(404, "파일 없음")
            out = {"kind": "file", "id": r[0], "ref": f"f{r[0]}", "name": r[1], "size": r[2],
                   "created_at": r[3], "uploader_ip": r[4], "uploader_agent": r[5], "upload_ms": r[6],
                   "download_url": _download_url("file", r[0])}
            if r[7] is not None:  # 폴더 안의 파일이면 어느 폴더의 어느 경로인지 알려준다
                out["bundle_ref"] = f"b{r[7]}"
                out["rel_path"] = r[8]
            return out
        cur = await conn.execute(
            "SELECT id, name, total_size, file_count, created_at, uploader_ip, uploader_agent, upload_ms "
            "FROM bundles WHERE id=? AND completed=1", (id_,))
        r = await cur.fetchone()
        if not r:
            raise HTTPException(404, "폴더 없음")
        cur = await conn.execute(
            "SELECT id, rel_path, size FROM files WHERE bundle_id=? ORDER BY rel_path", (id_,))
        members = [{"ref": f"f{m[0]}", "id": m[0], "rel_path": m[1], "size": m[2],
                    "download_url": _download_url("file", m[0])} for m in await cur.fetchall()]
    return {"kind": "bundle", "id": r[0], "ref": f"b{r[0]}", "name": r[1], "size": r[2],
            "file_count": r[3], "created_at": r[4], "uploader_ip": r[5], "uploader_agent": r[6],
            "upload_ms": r[7], "download_url": _download_url("bundle", r[0]), "files": members}


@router.api_route("/{ref}/download", methods=["GET", "HEAD"], summary="번호(f12/b3)로 바로 받기")
async def item_download(ref: str):
    """실제 다운로드 주소로 307 이동한다. curl 은 -L 로 따라간다. 폴더는 zip 으로 내려온다."""
    kind, id_ = _parse(ref)
    return RedirectResponse(_download_url(kind, id_), status_code=307)
