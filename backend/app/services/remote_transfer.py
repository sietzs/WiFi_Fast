"""SSH(SFTP) 전송 엔진. 보내기(보관함→원격)와 가져오기(원격→보관함)를 스레드에서 수행한다.

- 이어받기: 전송 중 파일은 '<이름>.wifi_fast.part'(원격) / 저장 폴더의 '.fetch_<해시>.part'(로컬)로 받고,
  끝나면 이름을 바꿔 확정한다. 다시 실행하면 .part 의 크기만큼 건너뛰고 이어서 보낸다.
- 이미 같은 크기로 완성된 파일은 건너뛴다.
- 진행 상황은 Job 객체에 쌓이고 화면이 주기적으로 읽어 간다.
"""
import hashlib
import posixpath
import stat as statmod
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app import config
from app.services import sshclient, storage

CHUNK = 1024 * 1024        # 한 번에 읽고 쓰는 크기
WORKERS = 3                # 폴더 안 파일을 동시에 전송하는 수
PART_SUFFIX = ".wifi_fast.part"
STALL_SEC = 60             # 이 시간 동안 데이터가 한 바이트도 안 오면 '멈춤'으로 보고 끊는다
RETRIES = 5                # 파일 하나당 멈춤·끊김 시 자동 재접속해서 이어받는 횟수


class Canceled(Exception):
    pass


@dataclass
class Job:
    direction: str                 # 'send' | 'fetch'
    host_name: str
    label: str                     # 화면에 보일 이름
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    state: str = "queued"          # queued/running/done/error/canceled
    total_bytes: int = 0
    done_bytes: int = 0            # 건너뛴 바이트 포함
    moved_bytes: int = 0           # 실제로 네트워크를 탄 바이트 (속도 계산용)
    files_total: int = 0
    files_done: int = 0
    error: str = ""
    started: float = field(default_factory=time.time)
    ended: float = 0.0
    cancel: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _t0: float = 0.0               # 실제 전송 시작 시각
    _clients: list = field(default_factory=list)   # 이 작업이 연 SSH 접속들 (중단 시 강제로 닫음)
    partial: list = field(default_factory=list)    # 가져오기: 지금까지 완성된 파일 (rel, stored, size)

    def attach(self, client) -> None:
        """작업이 쓰는 SSH 접속을 등록한다. 이미 중단됐으면 바로 닫는다."""
        with self._lock:
            self._clients.append(client)
        if self.cancel.is_set():
            client.close()

    def abort(self) -> None:
        """중단 버튼: 신호만 주면 응답을 기다리며 멈춘 스레드가 못 알아채므로 접속 자체를 닫아 깨운다."""
        self.cancel.set()
        with self._lock:
            clients = list(self._clients)
        for c in clients:
            try:
                c.close()
            except Exception:
                pass

    def add(self, n: int) -> None:
        with self._lock:
            self.done_bytes += n
            self.moved_bytes += n

    def skip(self, n: int) -> None:
        with self._lock:
            self.done_bytes += n

    def file_done(self) -> None:
        with self._lock:
            self.files_done += 1

    def snapshot(self) -> dict:
        now = self.ended or time.time()
        el = max(now - self._t0, 1e-6) if self._t0 else 0
        speed = self.moved_bytes / el if el and self.state == "running" else 0
        remain = max(self.total_bytes - self.done_bytes, 0)
        return {
            "id": self.id, "direction": self.direction, "host": self.host_name, "label": self.label,
            "state": self.state, "total_bytes": self.total_bytes, "done_bytes": self.done_bytes,
            "files_total": self.files_total, "files_done": self.files_done,
            "speed_bps": speed, "eta_sec": (remain / speed) if speed > 0 else None,
            "error": self.error, "started": self.started, "ended": self.ended,
        }


JOBS: dict[str, Job] = {}


def _check(job: Job) -> None:
    if job.cancel.is_set():
        raise Canceled()


def _mkdirs(sftp, path: str) -> None:
    """원격에 폴더를 (mkdir -p) 만든다."""
    parts = []
    p = path
    while p not in ("", "/"):
        try:
            sftp.stat(p)
            break
        except IOError:
            parts.append(p)
            p = posixpath.dirname(p)
    for d in reversed(parts):
        try:
            sftp.mkdir(d)
        except IOError:
            sftp.stat(d)  # 동시에 다른 스레드가 만들었으면 통과


# ───────── 보내기 ─────────
def _put_file(sftp, job: Job, local: Path, remote: str, size: int) -> None:
    try:
        if sftp.stat(remote).st_size == size:   # 이미 완성되어 있음
            job.skip(size)
            job.file_done()
            return
    except IOError:
        pass
    _mkdirs(sftp, posixpath.dirname(remote))
    part = remote + PART_SUFFIX
    off = 0
    try:
        ps = sftp.stat(part).st_size
        if 0 < ps <= size:
            off = ps
    except IOError:
        pass
    with open(local, "rb") as lf, sftp.open(part, "r+b" if off else "wb") as rf:
        rf.set_pipelined(True)
        if off:
            lf.seek(off)
            rf.seek(off)
            job.skip(off)
        while True:
            _check(job)
            buf = lf.read(CHUNK)
            if not buf:
                break
            rf.write(buf)
            job.add(len(buf))
    if sftp.stat(part).st_size != size:
        raise IOError(f"원격 크기 불일치: {remote}")
    try:
        sftp.posix_rename(part, remote)
    except (IOError, AttributeError):
        try:
            sftp.remove(remote)
        except IOError:
            pass
        sftp.rename(part, remote)
    job.file_done()


def run_send(job: Job, h: sshclient.HostInfo, files: list[tuple[Path, str, int]]) -> None:
    """files: (로컬 경로, 원격 전체 경로, 크기) 목록."""
    job.total_bytes = sum(s for _, _, s in files)
    job.files_total = len(files)
    job.state = "running"
    job._t0 = time.time()
    client, _ = sshclient.connect(h)
    job.attach(client)
    try:
        def work(item):
            local, remote, size = item
            sftp = client.open_sftp()
            try:
                _put_file(sftp, job, local, remote, size)
            finally:
                sftp.close()
        with ThreadPoolExecutor(WORKERS) as ex:
            futs = [ex.submit(work, it) for it in files]
            for f in futs:
                f.result()
    finally:
        client.close()


# ───────── 가져오기 ─────────
def _walk_remote(sftp, base: str):
    """원격 폴더를 훑어 (원격 경로, 상대 경로, 크기) 를 낸다."""
    stack = [(base, "")]
    while stack:
        d, rel = stack.pop()
        for e in sftp.listdir_attr(d):
            full = posixpath.join(d, e.filename)
            r = posixpath.join(rel, e.filename) if rel else e.filename
            mode = e.st_mode
            if statmod.S_ISLNK(mode):
                try:
                    st = sftp.stat(full)
                    mode, e.st_size = st.st_mode, st.st_size
                except IOError:
                    continue
            if statmod.S_ISDIR(mode):
                stack.append((full, r))
            elif statmod.S_ISREG(mode):
                yield full, r, e.st_size


def _part_path(host_id: int, remote: str, size: int, mtime: int) -> Path:
    key = hashlib.sha1(f"{host_id}|{remote}|{size}|{mtime}".encode()).hexdigest()
    return config.STORAGE_DIR / f".fetch_{key}.part"


def _done_path(part: Path) -> Path:
    """완성 표시 파일: 이 원격 파일을 이미 받았고 어떤 이름으로 저장했는지 적어 둔다 (재시도 때 건너뛰기용)."""
    return part.with_name(part.name[: -len(".part")] + ".done")


def _download(sftp, job: Job, remote: str, size: int, part: Path, cnt: list) -> None:
    """part 파일 크기부터 이어서 remote 를 끝까지 받는다. 멈추면 socket.timeout 이 난다."""
    sftp.get_channel().settimeout(STALL_SEC)   # 응답이 STALL_SEC 동안 없으면 예외 → 무한 대기 방지
    off = part.stat().st_size if part.exists() else 0
    if off > size:
        off = 0
    job.skip(off)
    cnt[0] += off          # 이번 시도에서 진행률에 더한 양 (실패 시 되돌리기용)
    if off == size:
        return
    with sftp.open(remote, "rb") as rf, open(part, "r+b" if off else "wb") as lf:
        lf.seek(off)
        # readv: 여러 구간을 미리 요청(파이프라이닝)해 왕복 지연을 숨긴다
        ranges = [(o, min(CHUNK, size - o)) for o in range(off, size, CHUNK)]
        for data in rf.readv(ranges, max_concurrent_prefetch_requests=64):
            _check(job)
            lf.write(data)
            job.add(len(data))
            cnt[0] += len(data)


def _get_file(open_sftp, job: Job, host_id: int, remote: str, size: int, mtime: int) -> tuple[str, int]:
    """원격 파일 하나를 저장 폴더로 받아 (stored_name, size) 를 돌려준다.
    멈춤·끊김이면 새 SFTP 로 다시 접속해 받은 데까지 이어서 받는다 (최대 RETRIES 번)."""
    last = None
    for attempt in range(RETRIES + 1):
        _check(job)
        cnt = [0]
        sftp = None
        try:
            sftp = open_sftp()
            # 원격 파일이 그 사이 바뀌었는지 확인 (아직 만들어지는 중인 파일 대비)
            st = sftp.stat(remote)
            size, mtime = st.st_size, int(st.st_mtime or 0)
            part = _part_path(host_id, remote, size, mtime)
            done = _done_path(part)
            # 이전 시도에서 이미 다 받아 둔 파일이면 다시 받지 않는다
            if done.exists():
                stored = done.read_text().strip()
                if stored and storage.path_of(stored).exists() and storage.path_of(stored).stat().st_size == size:
                    job.skip(size)
                    job.file_done()
                    return stored, size
            _download(sftp, job, remote, size, part, cnt)
            if part.stat().st_size != size:
                raise IOError(f"받은 크기 불일치: {remote}")
            st2 = sftp.stat(remote)
            if st2.st_size != size or int(st2.st_mtime or 0) != mtime:
                raise IOError(f"받는 도중 원격 파일이 바뀜(아직 만들어지는 중?): {remote}")
            stored = storage.new_stored_name(posixpath.basename(remote))
            part.rename(config.STORAGE_DIR / stored)
            done.write_text(stored)
            job.file_done()
            return stored, size
        except Canceled:
            raise
        except Exception as e:
            if job.cancel.is_set():
                raise Canceled()
            last = e
            with job._lock:   # 이번 시도에서 센 바이트는 되돌린다 (다음 시도가 part 크기부터 다시 셈)
                job.done_bytes -= cnt[0]
            time.sleep(min(5 * (attempt + 1), 30))
        finally:
            if sftp is not None:
                try:
                    sftp.close()
                except Exception:
                    pass
    raise IOError(f"{RETRIES}번 재시도 후 실패: {remote} ({type(last).__name__}: {last})")


def run_fetch(job: Job, h: sshclient.HostInfo, host_id: int, remote_path: str):
    """원격 파일 또는 폴더를 받는다. 결과: (is_dir, base_name, [(rel_path, stored_name, size)])"""
    job.state = "running"
    job._t0 = time.time()
    holder = {"client": sshclient.connect(h)[0]}
    job.attach(holder["client"])
    conn_lock = threading.Lock()

    def open_sftp():
        """SFTP 채널을 연다. 접속이 끊겼으면 새로 접속한다 (재시도용)."""
        with conn_lock:
            _check(job)
            tr = holder["client"].get_transport()
            if tr is None or not tr.is_active():
                holder["client"] = sshclient.connect(h)[0]
                job.attach(holder["client"])
            return holder["client"].open_sftp()

    try:
        sftp = open_sftp()
        st = sftp.stat(remote_path)
        base = posixpath.basename(remote_path.rstrip("/")) or "root"
        if statmod.S_ISDIR(st.st_mode):
            items = []
            for full, rel, size in _walk_remote(sftp, remote_path):
                items.append((full, rel, size, sftp.stat(full).st_mtime or 0))
            is_dir = True
        else:
            items = [(remote_path, base, st.st_size, st.st_mtime or 0)]
            is_dir = False
        sftp.close()
        job.total_bytes = sum(i[2] for i in items)
        job.files_total = len(items)
        if job.total_bytes > storage.free_space() - 1024**3:
            raise IOError("저장소 여유 공간이 부족합니다")
        out_lock = threading.Lock()

        def work(it):
            full, rel, size, mtime = it
            stored, sz = _get_file(open_sftp, job, host_id, full, size, int(mtime))
            with out_lock:
                job.partial.append((rel, stored, sz))   # 중단·실패해도 여기까지는 보관함에 올릴 수 있게

        with ThreadPoolExecutor(WORKERS) as ex:
            futs = [ex.submit(work, it) for it in items]
            err = None
            for f in futs:
                try:
                    f.result()
                except Exception as e:
                    # 진짜 원인(실패)을 우선 보고하고, 그 때문에 멈춘 나머지의 Canceled 는 뒤로
                    if err is None or (isinstance(err, Canceled) and not isinstance(e, Canceled)):
                        err = e
                    job.cancel.set()   # 하나가 실패하면 나머지도 멈춘다 (받은 건 partial 에 남음)
            if err:
                raise err
        return is_dir, base, list(job.partial)
    finally:
        for c in list(job._clients):
            try:
                c.close()
            except Exception:
                pass


def purge_stale_parts(max_age_days: int = 7) -> int:
    """오래된 가져오기 임시 파일(.fetch_*.part)을 정리한다."""
    n = 0
    limit = time.time() - max_age_days * 86400
    for p in config.STORAGE_DIR.glob(".fetch_*.part"):
        try:
            if p.stat().st_mtime < limit:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n
