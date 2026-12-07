"""SQLite 연결과 테이블 생성. 파일 목록과 업로드 세션 상태를 기록한다."""
import aiosqlite

from app import config

# 테이블 정의
# files: 업로드가 완료된 파일 목록
# upload_sessions: 진행 중/완료된 업로드 세션 (이어받기에 사용)
# received_chunks: 세션별로 받은 청크 번호
SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,          -- 화면에 보이는 파일명 (중복 시 번호 붙음)
    stored_name TEXT NOT NULL,   -- 디스크의 실제 파일명
    size INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS upload_sessions (
    id TEXT PRIMARY KEY,         -- uuid
    name TEXT NOT NULL,          -- 원본 파일명
    stored_name TEXT NOT NULL,   -- 디스크 실제 파일명
    size INTEGER NOT NULL,
    chunk_size INTEGER NOT NULL,
    total_chunks INTEGER NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS access_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    action TEXT NOT NULL,        -- upload_start / upload_done / download / delete / cancel
    file_id INTEGER,
    file_name TEXT,
    size INTEGER,                -- 파일 크기
    bytes INTEGER,               -- 실제 전송 바이트 (Range 다운로드는 일부일 수 있음)
    duration_ms INTEGER,         -- 소요 시간
    client_ip TEXT,
    same_subnet INTEGER,         -- 서버와 같은 서브넷(같은 망)인지
    user_agent TEXT,
    client_net TEXT,             -- 브라우저가 보고한 회선 정보 (X-Client-Net 헤더)
    detail TEXT
);
-- 폴더(폴더 업로드): 여러 파일을 하나의 단위로 보여주고 zip 으로 내려받는다
CREATE TABLE IF NOT EXISTS bundles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,          -- 화면에 보이는 이름 (완료 시 중복이면 번호 붙음)
    orig_name TEXT NOT NULL,     -- 원래 폴더명 (이어받기 매칭용)
    file_count INTEGER NOT NULL, -- 폴더 안의 파일 수
    total_size INTEGER NOT NULL, -- 폴더 전체 바이트
    completed INTEGER NOT NULL DEFAULT 0,
    uploader_ip TEXT,
    uploader_agent TEXT,
    upload_ms INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
-- 원격 서버 접속 정보 (비밀번호·개인키는 암호화해서 저장)
CREATE TABLE IF NOT EXISTS remote_hosts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,          -- 화면에 보일 별칭
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL,
    auth_type TEXT NOT NULL,     -- password / key
    secret_enc TEXT,             -- 암호화된 비밀번호 또는 개인키 본문
    key_path TEXT,               -- 서버에 있는 개인키 파일 경로 (key 방식, 본문 대신)
    key_passphrase_enc TEXT,
    host_key TEXT,               -- 처음 접속 때 기록한 호스트 키 지문
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS received_chunks (
    session_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    PRIMARY KEY (session_id, chunk_index)
);
"""


async def init_db() -> None:
    """서버 시작 시 테이블을 만든다. WAL 모드로 동시 접근 성능을 높인다."""
    async with aiosqlite.connect(config.DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA)
        # 기존 DB에 없던 컬럼을 추가한다 (이미 있으면 무시)
        for col in ("uploader_ip TEXT", "uploader_agent TEXT", "upload_ms INTEGER",
                    "bundle_id INTEGER", "rel_path TEXT"):
            try:
                await db.execute(f"ALTER TABLE files ADD COLUMN {col}")
            except Exception:
                pass
        for col in ("client_ip TEXT", "user_agent TEXT", "client_net TEXT",
                    "bundle_id INTEGER", "rel_path TEXT"):
            try:
                await db.execute(f"ALTER TABLE upload_sessions ADD COLUMN {col}")
            except Exception:
                pass
        await db.execute("CREATE INDEX IF NOT EXISTS idx_files_bundle ON files(bundle_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_sessions_bundle ON upload_sessions(bundle_id)")
        await db.commit()


class _Conn:
    """요청마다 쓸 DB 연결. async with 로 사용한다.

    청크 업로드가 동시에 여러 개 기록을 남기므로 잠금 대기를 넉넉히(60초) 둔다.
    기본값(5초)에서는 하드디스크가 바쁠 때 'database is locked' 오류가 났다.
    WAL 모드에서 synchronous=NORMAL 은 전원 차단이 아닌 프로세스 종료에는 안전하며,
    커밋마다 디스크 동기화를 기다리지 않아 훨씬 빠르다.
    """

    def __init__(self) -> None:
        self._c = aiosqlite.connect(config.DB_PATH, timeout=60)

    async def __aenter__(self) -> aiosqlite.Connection:
        conn = await self._c.__aenter__()
        await conn.execute("PRAGMA busy_timeout=60000")
        await conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    async def __aexit__(self, *exc):
        return await self._c.__aexit__(*exc)


def connect() -> _Conn:
    return _Conn()
