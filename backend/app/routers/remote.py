"""원격 SSH 전송 API: 접속 정보 등록/조회, 원격 폴더 둘러보기, 보내기·가져오기 작업."""
import asyncio
import posixpath
import stat as statmod
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import db, events
from app.routers.upload import unique_display_name
from app.services import netinfo, remote_transfer as rt, secrets, sshclient, storage

router = APIRouter(prefix="/api/remote", tags=["remote"])


# ───────── 접속 정보 ─────────
class HostIn(BaseModel):
    name: str
    host: str
    port: int = 22
    username: str
    auth_type: str                   # password | key
    password: str | None = None
    key_path: str | None = None      # 서버에 있는 개인키 파일 경로
    private_key: str | None = None   # 붙여넣은 개인키 본문
    key_passphrase: str | None = None


def _public(r) -> dict:
    """화면에 내려 줄 정보. 비밀번호·키 본문은 절대 포함하지 않는다."""
    return {"id": r[0], "name": r[1], "host": r[2], "port": r[3], "username": r[4],
            "auth_type": r[5], "key_path": r[6], "host_key": r[7], "created_at": r[8]}


_COLS = "id, name, host, port, username, auth_type, key_path, host_key, created_at"


async def _load_info(host_id: int) -> tuple[sshclient.HostInfo, str, int]:
    async with db.connect() as conn:
        cur = await conn.execute(
            "SELECT host, port, username, auth_type, secret_enc, key_path, key_passphrase_enc, host_key, name "
            "FROM remote_hosts WHERE id=?", (host_id,))
        r = await cur.fetchone()
    if not r:
        raise HTTPException(404, "등록된 서버가 아닙니다")
    sec = secrets.decrypt(r[4]) if r[4] else None
    info = sshclient.HostInfo(
        host=r[0], port=r[1], username=r[2], auth_type=r[3],
        password=sec if r[3] == "password" else None,
        key_text=sec if r[3] == "key" else None,
        key_path=r[5],
        key_passphrase=secrets.decrypt(r[6]) if r[6] else None,
        host_key=r[7])
    return info, r[8], host_id


async def _connect_test(info: sshclient.HostInfo) -> str:
    """접속해 보고 호스트 키 지문을 돌려준다. 실패하면 사람이 읽을 수 있는 오류로 바꾼다."""
    def go():
        c, fp = sshclient.connect(info, timeout=8)
        c.close()
        return fp
    try:
        return await asyncio.to_thread(go)
    except sshclient.HostKeyChanged as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # paramiko 예외 종류가 많아 한 번에 처리
        raise HTTPException(400, f"접속 실패: {type(e).__name__}: {e}")


@router.get("/hosts")
async def list_hosts():
    async with db.connect() as conn:
        cur = await conn.execute(f"SELECT {_COLS} FROM remote_hosts ORDER BY id")
        return [_public(r) for r in await cur.fetchall()]


@router.post("/hosts")
async def add_host(body: HostIn):
    if body.auth_type not in ("password", "key"):
        raise HTTPException(400, "auth_type 은 password 또는 key")
    if body.auth_type == "password" and not body.password:
        raise HTTPException(400, "비밀번호를 입력하세요")
    if body.auth_type == "key" and not (body.key_path or body.private_key):
        raise HTTPException(400, "개인키 경로 또는 본문이 필요합니다")
    info = sshclient.HostInfo(
        host=body.host.strip(), port=body.port, username=body.username.strip(),
        auth_type=body.auth_type, password=body.password,
        key_path=body.key_path or None, key_text=body.private_key or None,
        key_passphrase=body.key_passphrase or None)
    fp = await _connect_test(info)          # 등록 전에 접속이 되는지 확인하고 지문을 기록한다
    secret = body.password if body.auth_type == "password" else body.private_key
    async with db.connect() as conn:
        cur = await conn.execute(
            "INSERT INTO remote_hosts (name, host, port, username, auth_type, secret_enc, key_path, "
            "key_passphrase_enc, host_key) VALUES (?,?,?,?,?,?,?,?,?)",
            (body.name.strip() or body.host, info.host, info.port, info.username, info.auth_type,
             secrets.encrypt(secret) if secret else None, info.key_path,
             secrets.encrypt(body.key_passphrase) if body.key_passphrase else None, fp))
        await conn.commit()
        hid = cur.lastrowid
    events.publish({"type": "remote_hosts"})
    return {"id": hid, "host_key": fp}


@router.delete("/hosts/{host_id}")
async def delete_host(host_id: int):
    async with db.connect() as conn:
        await conn.execute("DELETE FROM remote_hosts WHERE id=?", (host_id,))
        await conn.commit()
    events.publish({"type": "remote_hosts"})
    return {"ok": True}


@router.post("/hosts/{host_id}/test")
async def test_host(host_id: int):
    info, _, _ = await _load_info(host_id)
    return {"ok": True, "host_key": await _connect_test(info)}


# ───────── 원격 폴더 둘러보기 ─────────
@router.get("/hosts/{host_id}/ls")
async def browse(host_id: int, path: str = ""):
    """원격 폴더 내용. path 가 비면 로그인 홈 폴더."""
    info, _, _ = await _load_info(host_id)

    def go():
        client, _ = sshclient.connect(info, timeout=8)
        try:
            sftp = client.open_sftp()
            cwd = sftp.normalize(path or ".")
            entries = []
            for e in sftp.listdir_attr(cwd):
                mode, size = e.st_mode, e.st_size
                if statmod.S_ISLNK(mode):
                    try:
                        st = sftp.stat(posixpath.join(cwd, e.filename))
                        mode, size = st.st_mode, st.st_size
                    except IOError:
                        continue
                entries.append({"name": e.filename, "is_dir": statmod.S_ISDIR(mode),
                                "size": size or 0, "mtime": e.st_mtime or 0})
            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return {"path": cwd, "parent": posixpath.dirname(cwd) if cwd != "/" else None,
                    "entries": entries}
        finally:
            client.close()
    try:
        return await asyncio.to_thread(go)
    except sshclient.HostKeyChanged as e:
        raise HTTPException(409, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "원격 경로가 없습니다")
    except Exception as e:
        raise HTTPException(400, f"원격 조회 실패: {type(e).__name__}: {e}")


# ───────── 전송 작업 ─────────
class SendIn(BaseModel):
    host_id: int
    ref: str | None = None          # f12(파일) 또는 b3(폴더) 하나
    file_ids: list[int] | None = None  # 폴더 안 파일 등을 골라서 여러 개 보낼 때의 파일 번호들
    dest_dir: str                   # 원격의 저장 폴더 (절대 경로)


class FetchIn(BaseModel):
    host_id: int
    remote_path: str    # 원격 파일 또는 폴더


async def _finish(job: rt.Job, client, action: str, size: int, detail: str) -> None:
    job.ended = time.time()
    ms = int((job.ended - job.started) * 1000)
    if job.state == "done":
        await netinfo.log(action, client, file_name=job.label, size=size, bytes_=job.moved_bytes,
                          duration_ms=ms, detail=detail)
    elif job.state in ("error", "canceled"):
        # 실패·중단도 기록으로 남긴다 (원인은 detail)
        why = "중단됨" if job.state == "canceled" else job.error
        await netinfo.log(action + "_fail", client, file_name=job.label, size=size or job.total_bytes,
                          bytes_=job.moved_bytes, duration_ms=ms, detail=f"{detail} · {why}"[:300])
    events.publish({"type": "remote_job", "id": job.id})
    events.publish({"type": "remote_done"})


async def _ticker(job: rt.Job) -> None:
    """작업이 도는 동안 0.5초마다 화면에 진행 상황을 알린다."""
    while job.state in ("queued", "running"):
        events.publish({"type": "remote_job", "id": job.id})
        await asyncio.sleep(0.5)


@router.post("/send")
async def send(body: SendIn, request: Request):
    info, host_name, hid = await _load_info(body.host_id)
    dest = body.dest_dir.rstrip("/") or "/"
    if not dest.startswith("/"):
        raise HTTPException(400, "원격 저장 폴더는 절대 경로여야 합니다")
    files: list[tuple] = []
    async with db.connect() as conn:
        if body.file_ids:
            # 고른 파일 여러 개: 폴더 안 파일은 '폴더이름/상대경로' 구조를 그대로 유지해서 보낸다
            ids = list(dict.fromkeys(body.file_ids))[:5000]
            rows = []
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                cur = await conn.execute(
                    "SELECT f.name, f.stored_name, f.size, f.rel_path, b.name FROM files f "
                    "LEFT JOIN bundles b ON b.id = f.bundle_id "
                    f"WHERE f.id IN ({','.join('?' * len(part))})", part)
                rows += await cur.fetchall()
            if not rows:
                raise HTTPException(404, "보관함에 없는 파일")
            for name, stored, size, rel, bname in rows:
                target = (posixpath.join(dest, storage.safe_name(bname), storage.safe_relpath(rel))
                          if bname and rel else posixpath.join(dest, storage.safe_name(name)))
                files.append((storage.path_of(stored), target, size))
            label = rows[0][0] if len(rows) == 1 else f"선택한 파일 {len(rows)}개"
        elif body.ref:
            kind, num = body.ref[:1], body.ref[1:]
            if kind not in ("f", "b") or not num.isdigit():
                raise HTTPException(400, "ref 는 f12 또는 b3 형식")
            if kind == "f":
                cur = await conn.execute("SELECT name, stored_name, size FROM files WHERE id=?", (int(num),))
                r = await cur.fetchone()
                if not r:
                    raise HTTPException(404, "보관함에 없는 파일")
                label = r[0]
                files.append((storage.path_of(r[1]), posixpath.join(dest, storage.safe_name(r[0])), r[2]))
            else:
                cur = await conn.execute("SELECT name FROM bundles WHERE id=? AND completed=1", (int(num),))
                b = await cur.fetchone()
                if not b:
                    raise HTTPException(404, "보관함에 없는 폴더")
                label = b[0]
                cur = await conn.execute(
                    "SELECT stored_name, rel_path, size FROM files WHERE bundle_id=?", (int(num),))
                for sn, rel, size in await cur.fetchall():
                    files.append((storage.path_of(sn),
                                  posixpath.join(dest, storage.safe_name(b[0]), storage.safe_relpath(rel)), size))
        else:
            raise HTTPException(400, "ref 또는 file_ids 가 필요합니다")
    job = rt.Job(direction="send", host_name=host_name, label=label)
    rt.JOBS[job.id] = job
    c = netinfo.client_of(request)
    total = sum(f[2] for f in files)

    async def runner():
        tick = asyncio.create_task(_ticker(job))
        try:
            await asyncio.to_thread(rt.run_send, job, info, files)
            job.state = "done"
        except rt.Canceled:
            job.state = "canceled"
        except Exception as e:
            job.state, job.error = "error", f"{type(e).__name__}: {e}"
        finally:
            await _finish(job, c, "remote_send", total, f"{info.username}@{info.host}:{dest}")
            tick.cancel()
    asyncio.create_task(runner())
    return job.snapshot()


@router.post("/fetch")
async def fetch(body: FetchIn, request: Request):
    info, host_name, hid = await _load_info(body.host_id)
    if not body.remote_path.startswith("/"):
        raise HTTPException(400, "원격 경로는 절대 경로여야 합니다")
    job = rt.Job(direction="fetch", host_name=host_name,
                 label=posixpath.basename(body.remote_path.rstrip("/")) or body.remote_path)
    rt.JOBS[job.id] = job
    c = netinfo.client_of(request)

    async def runner():
        tick = asyncio.create_task(_ticker(job))
        total = 0
        try:
            is_dir, base, out = await asyncio.to_thread(rt.run_fetch, job, info, hid, body.remote_path)
            total = sum(s for _, _, s in out)
            await _register(is_dir, base, out, info, job)   # 보관함에 등록
            job.state = "done"
        except rt.Canceled:
            job.state = "canceled"
        except Exception as e:
            job.state, job.error = "error", f"{type(e).__name__}: {e}"
        finally:
            if job.state != "done" and job.partial:
                # 중단·실패여도 다 받은 파일은 보관함에 올린다. 같은 폴더를 다시 받으면
                # 받은 파일은 건너뛰고, 끝나면 이 '(일부)' 묶음을 완성본으로 바꾼다.
                try:
                    base = posixpath.basename(body.remote_path.rstrip("/")) or "root"
                    await _register(True, base + " (일부)", list(job.partial), info, job)
                except Exception as e:
                    job.error = (job.error + f" · 일부 등록 실패: {e}").strip(" ·")
            await _finish(job, c, "remote_fetch", total or job.total_bytes,
                          f"{info.username}@{info.host}:{body.remote_path}")
            tick.cancel()
    asyncio.create_task(runner())
    return job.snapshot()


async def _register(is_dir: bool, base: str, out, info: sshclient.HostInfo, job: rt.Job) -> None:
    """받은 파일을 보관함 목록(files/bundles 테이블)에 올린다."""
    ms = int((time.time() - job.started) * 1000)
    agent = f"ssh {info.username}@{info.host}"
    async with db.connect() as conn:
        # 예전 중단 때 올린 '(일부)' 묶음 중 이번 결과에 파일이 모두 포함된 것은 목록에서 뺀다
        # (디스크 파일은 이번 결과가 그대로 이어 쓰므로 지우지 않는다)
        mine = {stored for _, stored, _ in out}
        cur = await conn.execute("SELECT id FROM bundles WHERE orig_name LIKE '% (일부)' AND uploader_agent=?", (agent,))
        for (bid_old,) in await cur.fetchall():
            c2 = await conn.execute("SELECT stored_name FROM files WHERE bundle_id=?", (bid_old,))
            olds = {r[0] for r in await c2.fetchall()}
            if olds and olds <= mine:
                await conn.execute("DELETE FROM files WHERE bundle_id=?", (bid_old,))
                await conn.execute("DELETE FROM bundles WHERE id=?", (bid_old,))
        if is_dir:
            cur = await conn.execute("SELECT name FROM bundles WHERE completed=1")
            display = unique_display_name({r[0] for r in await cur.fetchall()}, base)
            cur = await conn.execute(
                "INSERT INTO bundles (name, orig_name, file_count, total_size, completed, uploader_ip, "
                "uploader_agent, upload_ms) VALUES (?,?,?,?,1,?,?,?)",
                (display, base, len(out), sum(s for _, _, s in out), info.host, agent, ms))
            bid = cur.lastrowid
            for rel, stored, size in out:
                rel = storage.safe_relpath(rel)
                await conn.execute(
                    "INSERT INTO files (name, stored_name, size, uploader_ip, uploader_agent, upload_ms, "
                    "bundle_id, rel_path) VALUES (?,?,?,?,?,?,?,?)",
                    (rel.rsplit("/", 1)[-1], stored, size, info.host, agent, ms, bid, rel))
        else:
            cur = await conn.execute("SELECT name FROM files WHERE bundle_id IS NULL")
            display = unique_display_name({r[0] for r in await cur.fetchall()}, base)
            _, stored, size = out[0]
            await conn.execute(
                "INSERT INTO files (name, stored_name, size, uploader_ip, uploader_agent, upload_ms) "
                "VALUES (?,?,?,?,?,?)", (display, stored, size, info.host, agent, ms))
        await conn.commit()


@router.get("/jobs")
async def jobs():
    return sorted((j.snapshot() for j in rt.JOBS.values()), key=lambda x: -x["started"])[:30]


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: str):
    j = rt.JOBS.get(job_id)
    if not j:
        raise HTTPException(404, "작업 없음")
    j.abort()   # 신호 + 열린 SSH 접속을 닫아 응답 대기 중인 스레드까지 즉시 깨운다
    return {"ok": True}


@router.delete("/jobs")
async def clear_finished():
    for k in [k for k, j in rt.JOBS.items() if j.state in ("done", "error", "canceled")]:
        rt.JOBS.pop(k, None)
    events.publish({"type": "remote_job"})
    return {"ok": True}
