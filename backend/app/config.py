"""서버 설정값 모음. 환경변수로 덮어쓸 수 있다."""
import os
from pathlib import Path

# 업로드된 파일이 실제로 저장되는 폴더 (기본: 프로젝트의 storage/, 대용량 디스크를 쓰려면 환경변수로 지정)
STORAGE_DIR = Path(os.getenv("WIFI_FAST_STORAGE", str(Path(__file__).resolve().parents[2] / "storage")))

# 업로드 세션·파일 목록을 기록하는 SQLite 파일
DB_PATH = Path(os.getenv("WIFI_FAST_DB", str(STORAGE_DIR / "wifi_fast.db")))

# 청크 하나의 크기 (바이트). 16MB가 LAN 환경에서 무난한 기본값
CHUNK_SIZE = int(os.getenv("WIFI_FAST_CHUNK_SIZE", 16 * 1024 * 1024))

# 서버가 열리는 주소와 포트
HOST = os.getenv("WIFI_FAST_HOST", "0.0.0.0")
PORT = int(os.getenv("WIFI_FAST_PORT", 8282))

# 저장 폴더가 없으면 만든다
STORAGE_DIR.mkdir(parents=True, exist_ok=True)
