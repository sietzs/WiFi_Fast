#!/usr/bin/env python3
"""WiFi_Fast 명령행 클라이언트. 다른 리눅스 서버에서 API 로 올리고 내려받는다.

표준 라이브러리만 쓰므로 python3 만 있으면 설치 없이 동작한다.

  # 스크립트 받기 (서버가 직접 내려준다)
  curl -O http://localhost:8282/api/cli.py

  python3 cli.py config --set-dir ~/models   # 기본 저장 폴더를 한 번 설정 (서버 주소는 --set-url)
  python3 cli.py ls                          # 보관함 목록
  python3 cli.py get gemma4_cp3 -o ./models  # 폴더 → ./models/gemma4_cp3/ 아래에 파일별로 (이어받기 가능)
  python3 cli.py get gemma4_cp3 --zip        # 폴더를 zip 하나로 (이어받기 불가)
  python3 cli.py get report.pdf              # 낱개 파일
  python3 cli.py get b3 f7                   # 번호로 지정 (b=폴더, f=파일)
  python3 cli.py put ./final_adapter         # 폴더 → 폴더로 업로드 (이어받기 가능)
  python3 cli.py put ./big.bin               # 파일 업로드

서버 주소: --url > 환경변수 WIFI_FAST_URL > config 설정 > 기본 http://localhost:8282
저장 폴더: -o > 환경변수 WIFI_FAST_DIR > config 설정 > 현재 폴더
인증이 없으므로 신뢰하는 내부망에서만 쓴다.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CONF_PATH = os.path.expanduser("~/.wifi_fast.json")  # python3 cli.py config 로 저장되는 개인 설정


def load_conf() -> dict:
    try:
        with open(CONF_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# 우선순위: 명령행 옵션 > 환경변수 > 설정 파일 > 기본값
DEFAULT_URL = os.environ.get("WIFI_FAST_URL") or load_conf().get("url") or "http://localhost:8282"
READ_BLOCK = 4 * 1024 * 1024
IGNORED = {".DS_Store", "Thumbs.db", "desktop.ini"}


def human(n: float) -> str:
    """바이트를 읽기 쉬운 단위로."""
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return str(n)


class Progress:
    """여러 스레드가 올린/받은 바이트를 합산해 주기적으로 한 줄로 출력한다."""

    def __init__(self, total: int, label: str) -> None:
        self.total, self.label = total, label
        self.done = 0
        self.skipped = 0  # 이미 있어서 건너뛴 바이트: 진행률에는 넣되 속도 계산에서는 뺀다
        self.lock = threading.Lock()
        self.t0 = time.time()
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, n: int) -> None:
        with self.lock:
            self.done += n

    def skip(self, n: int) -> None:
        with self.lock:
            self.done += n
            self.skipped += n

    def _line(self) -> str:
        with self.lock:
            d, sk = self.done, self.skipped
        dt = max(time.time() - self.t0, 0.001)
        pct = d / self.total * 100 if self.total else 100
        return f"  {self.label} {pct:5.1f}%  {human(d)} / {human(self.total)}  {human((d - sk) / dt)}/s"

    def _run(self) -> None:
        while not self.stop.wait(3):
            print(self._line(), flush=True)

    def finish(self) -> None:
        self.stop.set()
        print(self._line() + "  완료", flush=True)


def with_retry(fn, tries: int = 5):
    """일시적 서버 오류(5xx)와 연결 오류는 점점 길게 기다리며 다시 시도한다."""
    for i in range(tries):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == tries - 1:
                raise
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if i == tries - 1:
                raise
        time.sleep(min(2 ** i, 10))


def api(base: str, method: str, path: str, body=None, headers=None, raw: bool = False):
    def go():
        req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
            return data if raw else (json.loads(data) if data else {})
    return with_retry(go)


def jpost(base: str, path: str, obj: dict):
    return api(base, "POST", path, json.dumps(obj).encode(), {"Content-Type": "application/json"})


def resolve_out(opt) -> str:
    """내려받을 폴더. -o > WIFI_FAST_DIR > 설정 파일 > 현재 폴더 순서로 정한다."""
    path = opt or os.environ.get("WIFI_FAST_DIR") or load_conf().get("dir") or "."
    return os.path.abspath(os.path.expanduser(path))


def check_space(out: str, need: int) -> None:
    """저장 폴더의 여유 공간이 모자라면 받기 전에 중단한다."""
    probe = out
    while not os.path.exists(probe):  # 아직 안 만든 폴더면 존재하는 상위 폴더로 확인
        probe = os.path.dirname(probe) or "/"
    free = shutil.disk_usage(probe).free
    print(f"  저장 위치: {out}")
    print(f"  필요 공간: {human(need)}   여유 공간: {human(free)}")
    if need + 100 * 1024 * 1024 > free:
        raise SystemExit("여유 공간이 부족합니다. -o 로 다른 폴더를 지정하거나 공간을 확보하세요.")


# ------------------------------------------------------------------ 목록 / 지정

def fetch_lists(base: str):
    return api(base, "GET", "/api/bundles"), api(base, "GET", "/api/files")


def local_time(base: str, text: str, offset_sec: int) -> str:
    """서버가 준 시각 문자열(서버 시간대)을 이 컴퓨터의 시간대로 바꿔 'YYYY-MM-DD HH:MM:SS' 로."""
    try:
        t = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        utc = (t - timedelta(seconds=offset_sec)).replace(tzinfo=timezone.utc)
        return utc.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text


def cmd_ls(args) -> None:
    bundles, files = fetch_lists(args.url)
    try:
        off = int(api(args.url, "GET", "/api/info").get("tz_offset_sec", 0))
    except Exception:  # 예전 서버라 값이 없으면 변환하지 않는다
        off = 0
    for x in bundles + files:
        x["created_at"] = local_time(args.url, x["created_at"], off)
    rows = [("폴더", f"b{b['id']}", b["name"], b["total_size"], f"{b['file_count']}개 파일", b["created_at"]) for b in bundles]
    rows += [("파일", f"f{f['id']}", f["name"], f["size"], "-", f["created_at"]) for f in files]
    rows.sort(key=lambda r: r[5], reverse=True)
    if not rows:
        print("보관함이 비어 있습니다")
        return
    print(f"{'구분':<4} {'번호':<6} {'크기':>10}  {'내용':<10} {'업로드 시각':<19}  이름")
    for kind, ident, name, size, extra, at in rows:
        print(f"{kind:<4} {ident:<6} {human(size):>10}  {extra:<10} {at:<19}  {name}")


def resolve(base: str, ref: str):
    """'b3'/'f7' 번호 또는 이름으로 대상을 찾는다. 이름이 겹치면 폴더, 그다음 최신 항목."""
    bundles, files = fetch_lists(base)
    m = re.fullmatch(r"([bf])(\d+)", ref)
    if m:
        want = int(m.group(2))
        if m.group(1) == "b":
            for x in bundles:
                if x["id"] == want:
                    return "bundle", x
        else:
            for x in files:
                if x["id"] == want:
                    return "file", x
            # 폴더 안의 파일 번호도 받을 수 있다 (목록에는 안 보이고 폴더 상세에 있다)
            for b in bundles:
                for mem in b["files"]:
                    if mem["id"] == want:
                        return "file", {"id": mem["id"], "name": mem["name"], "size": mem["size"]}
        raise SystemExit(f"찾을 수 없음: {ref}")
    for b in bundles:
        if b["name"] == ref:
            return "bundle", b
    for f in files:
        if f["name"] == ref:
            return "file", f
    raise SystemExit(f"찾을 수 없음: {ref}   (python3 cli.py ls 로 목록 확인)")


# ------------------------------------------------------------------ 다운로드

def download_file(base: str, url_path: str, dest: str, size: int, prog: Progress) -> str:
    """파일 하나를 받는다. 중간 파일(.part)이 있으면 Range 로 이어받고, 이미 있으면 건너뛴다."""
    if os.path.exists(dest) and os.path.getsize(dest) == size:
        prog.skip(size)
        return "skip"
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    if size == 0:  # 빈 파일은 받을 내용이 없으므로 만들기만 한다
        open(dest, "wb").close()
        return "ok"
    part = dest + ".part"

    def once() -> None:
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have > size:  # 크기가 안 맞는 잔여물은 버리고 처음부터
            os.remove(part)
            have = 0
        if have:
            prog.skip(have)  # 이전에 받아 둔 분량은 진행률에만 반영
        if have == size:
            return
        headers = {"Range": f"bytes={have}-"} if have else {}
        req = urllib.request.Request(base + url_path, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            mode = "ab" if (have and r.status == 206) else "wb"
            if mode == "wb" and have:
                prog.skip(-have)  # 서버가 Range 를 무시해 처음부터 받는 경우 보정
                have = 0
            with open(part, mode) as out:
                while True:
                    blk = r.read(READ_BLOCK)
                    if not blk:
                        break
                    out.write(blk)
                    prog.add(len(blk))

    with_retry(once)
    if os.path.getsize(part) != size:
        raise RuntimeError(f"크기 불일치: {dest} ({os.path.getsize(part)} != {size})")
    os.replace(part, dest)
    return "ok"


def cmd_get(args) -> None:
    args.out = resolve_out(args.out)
    for ref in args.names:
        kind, item = resolve(args.url, ref)
        if kind == "file":
            dest = os.path.join(args.out, item["name"])
            print(f"[파일] {item['name']}  {human(item['size'])}")
            have = os.path.getsize(dest) if os.path.exists(dest) else 0
            check_space(args.out, 0 if have == item["size"] else item["size"])
            os.makedirs(args.out, exist_ok=True)
            prog = Progress(item["size"], item["name"])
            download_file(args.url, f"/api/files/{item['id']}/download", dest, item["size"], prog)
            prog.finish()
            print("  →", dest)
        elif args.zip:
            dest = os.path.join(args.out, item["name"] + ".zip")
            print(f"[폴더 zip] {item['name']}  {human(item['total_size'])}")
            check_space(args.out, item["total_size"])
            os.makedirs(args.out, exist_ok=True)
            # zip 은 서버가 즉석에서 만들어 보내므로 크기를 미리 알 수 없고 이어받기도 안 된다
            t0, n = time.time(), 0
            req = urllib.request.Request(args.url + f"/api/bundles/{item['id']}/download")
            with urllib.request.urlopen(req) as r, open(dest + ".part", "wb") as out:
                while True:
                    blk = r.read(READ_BLOCK)
                    if not blk:
                        break
                    out.write(blk)
                    n += len(blk)
            os.replace(dest + ".part", dest)
            print(f"  → {dest}  {human(n)}  {human(n / max(time.time() - t0, 0.001))}/s")
        else:
            root = os.path.join(args.out, item["name"])
            members = item["files"]
            print(f"[폴더] {item['name']}  {item['file_count']}개 파일  {human(item['total_size'])}")
            # 이미 완전히 받아 둔 파일은 빼고 실제로 더 받아야 할 용량만 계산한다
            need = 0
            for m in members:
                dp = os.path.join(root, *m["rel_path"].split("/"))
                if not (os.path.exists(dp) and os.path.getsize(dp) == m["size"]):
                    need += m["size"]
            check_space(root, need)
            os.makedirs(root, exist_ok=True)
            prog = Progress(item["total_size"], item["name"])
            skipped = 0
            with cf.ThreadPoolExecutor(args.jobs) as ex:
                futs = [
                    ex.submit(download_file, args.url, f"/api/files/{m['id']}/download",
                              os.path.join(root, *m["rel_path"].split("/")), m["size"], prog)
                    for m in members
                ]
                for f in futs:
                    if f.result() == "skip":
                        skipped += 1
            prog.finish()
            print(f"  → {root}  (이미 있어 건너뜀 {skipped}개)")


# ------------------------------------------------------------------ 업로드

def put_chunk(base: str, uid: str, idx: int, path: str, cs: int, size: int, prog: Progress) -> None:
    with open(path, "rb") as f:
        f.seek(idx * cs)
        data = f.read(min(cs, size - idx * cs))
    api(base, "PUT", f"/api/upload/{uid}/chunk/{idx}", data, {"Content-Type": "application/octet-stream"})
    prog.add(len(data))


def upload_one(base: str, path: str, rel: str, size: int, bundle_id, chunk_jobs: int, prog: Progress) -> None:
    """파일 하나를 청크로 나눠 올린다. 서버가 이미 가진 청크·파일은 건너뛴다."""
    info = jpost(base, "/api/upload/init", {
        "name": os.path.basename(rel), "size": size, "bundle_id": bundle_id,
        "rel_path": rel if bundle_id is not None else None,
    })
    cs = info["chunk_size"]
    if info.get("done"):
        prog.skip(size)
        return
    have = set(info["received"])
    for i in have:  # 이미 서버에 있는 청크는 진행률에만 반영
        prog.skip(min(cs, size - i * cs))
    todo = [i for i in range(info["total_chunks"]) if i not in have]
    with cf.ThreadPoolExecutor(chunk_jobs) as ex:
        for f in [ex.submit(put_chunk, base, info["upload_id"], i, path, cs, size, prog) for i in todo]:
            f.result()
    api(base, "POST", f"/api/upload/{info['upload_id']}/complete")


def cmd_put(args) -> None:
    for src in args.paths:
        src = os.path.abspath(src)
        if os.path.isdir(src):
            name = os.path.basename(src.rstrip("/"))
            entries = []
            for root, _, fs in os.walk(src):
                for fn in fs:
                    if fn in IGNORED:
                        continue
                    full = os.path.join(root, fn)
                    entries.append((os.path.relpath(full, src).replace(os.sep, "/"), full, os.path.getsize(full)))
            entries.sort()
            total = sum(e[2] for e in entries)
            print(f"[폴더 업로드] {name}  {len(entries)}개 파일  {human(total)}")
            b = jpost(args.url, "/api/bundles/init", {"name": name, "file_count": len(entries), "total_size": total})
            if b["resumed"]:
                print("  이전에 중단된 같은 폴더를 이어서 올립니다")
            prog = Progress(total, name)
            # 브라우저와 같은 구성: 파일 2개 × 청크 3개 = 동시 6
            with cf.ThreadPoolExecutor(2) as ex:
                for f in [ex.submit(upload_one, args.url, p, rel, sz, b["bundle_id"], 3, prog)
                          for rel, p, sz in entries]:
                    f.result()
            r = jpost(args.url, f"/api/bundles/{b['bundle_id']}/complete", {})
            prog.finish()
            print(f"  → 보관함 등록: {r['name']} (b{r['id']})")
        else:
            size = os.path.getsize(src)
            print(f"[파일 업로드] {os.path.basename(src)}  {human(size)}")
            prog = Progress(size, os.path.basename(src))
            upload_one(args.url, src, os.path.basename(src), size, None, 6, prog)
            prog.finish()


def cmd_config(args) -> None:
    """서버 주소와 기본 저장 폴더를 ~/.wifi_fast.json 에 저장하거나 현재 설정을 보여준다."""
    conf = load_conf()
    changed = False
    if args.set_url:
        conf["url"] = args.set_url.rstrip("/")
        changed = True
    if args.set_dir:
        conf["dir"] = os.path.abspath(os.path.expanduser(args.set_dir))
        changed = True
    if args.reset:
        conf, changed = {}, True
    if changed:
        with open(CONF_PATH, "w") as f:
            json.dump(conf, f, ensure_ascii=False, indent=2)
        print(f"저장했습니다: {CONF_PATH}")
    print(f"서버 주소      : {args.url}")
    print(f"기본 저장 폴더 : {resolve_out(None)}")
    print(f"설정 파일      : {CONF_PATH} ({'있음' if conf else '없음'})")


def main() -> None:
    ap = argparse.ArgumentParser(description="WiFi_Fast 명령행 클라이언트")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"서버 주소 (기본 {DEFAULT_URL})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ls", help="보관함 목록")
    g = sub.add_parser("get", help="내려받기 (이름 또는 b번호/f번호)")
    g.add_argument("names", nargs="+")
    g.add_argument("-o", "--out", default=None,
                   help="저장할 폴더. 생략하면 WIFI_FAST_DIR, 설정 파일(config), 현재 폴더 순서")
    g.add_argument("--zip", action="store_true", help="폴더를 zip 하나로 받기")
    g.add_argument("-j", "--jobs", type=int, default=4, help="폴더 안 파일 동시 다운로드 수")
    c = sub.add_parser("config", help="서버 주소·기본 저장 폴더 설정/확인")
    c.add_argument("--set-url", help="서버 주소를 저장 (예: http://localhost:8282)")
    c.add_argument("--set-dir", help="기본 저장 폴더를 저장 (예: ~/models)")
    c.add_argument("--reset", action="store_true", help="저장한 설정 지우기")
    p = sub.add_parser("put", help="업로드 (파일 또는 폴더)")
    p.add_argument("paths", nargs="+")
    args = ap.parse_args()
    args.url = args.url.rstrip("/")
    try:
        {"ls": cmd_ls, "get": cmd_get, "put": cmd_put, "config": cmd_config}[args.cmd](args)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail", "")
        except Exception:
            detail = ""
        sys.exit(f"서버 오류 {e.code}: {detail}")
    except urllib.error.URLError as e:
        sys.exit(f"서버에 연결할 수 없습니다 ({args.url}): {e.reason}")
    except KeyboardInterrupt:
        sys.exit("\n중단됨. 같은 명령을 다시 실행하면 이어서 진행합니다.")


if __name__ == "__main__":
    main()
