# 🛵 WiFi Fast

같은 사내망(LAN·와이파이)에서 수십 GB 파일을 브라우저로 빠르게 주고받는 셀프호스팅 파일 서버.

![WiFi Fast 메인 화면](docs/screenshots/main.png)

- [소개](#소개)
- [기능](#기능)
- [스크린샷](#스크린샷)
- [실행](#실행)
- [원격 서버로 보내기·가져오기 (SSH/SFTP)](#원격-서버로-보내기가져오기-sshsftp)
- [CLI·API](#cliapi)
- [동작 원리](#동작-원리)
- [설정](#설정)
- [보안](#보안)
- [개발](#개발)

## 소개

모델 가중치·데이터셋처럼 큰 파일을 같은 사무실의 PC와 서버 사이에서 옮길 때, USB나 메신저·클라우드는 느리거나 용량 제한이 있고
일반 웹 업로드는 중간에 끊기면 처음부터 다시 보내야 한다. WiFi Fast는 한 PC를 저장소 서버로 띄워 두고,
같은 망의 다른 기기는 설치 없이 브라우저로 접속해 파일을 조각 단위로 병렬 전송하고 끊기면 이어서 보내도록 만든 도구다.

## 기능

- 파일·폴더 끌어다 놓기 업로드 (폴더는 한 항목으로 보관, zip 으로 받기)
- 16MB 청크 병렬 업로드, 끊김 후 이어 올리기 / Range 이어받기 다운로드
- 파일별 진행률·속도·남은 시간, SSE 로 다른 기기 변경 실시간 반영
- 보관함 검색·정렬, 폴더 내용 보기 및 일부 파일만 선택
- SSH/SFTP 원격 서버로 보내기·가져오기 (이어서 전송)
- 전송 기록 (접속 IP, 같은 망 여부, 전송량·속도)
- 브라우저 없는 서버용 CLI(`cli.py`)와 REST API

## 스크린샷

| 원격 서버 등록 (SSH) | CLI·도움말 |
|---|---|
| ![원격 서버](docs/screenshots/remote.png) | ![도움말](docs/screenshots/help.png) |

## 실행

필요: Python 3.12+ 와 [uv](https://docs.astral.sh/uv/), Node.js 20+ (리눅스 서버 기준)

```bash
git clone https://github.com/sietzs/WiFi_Fast.git
cd WiFi_Fast
```

```bash
./run.sh            # 프론트 빌드 + 서버 실행 (처음 또는 코드 변경 후)
./run.sh --no-build # 빌드 생략하고 바로 실행
```

실행 후 이 PC에서는 `http://localhost:8282` 로 열고, 같은 망의 다른 PC에서는 화면에 출력된 주소로 연다.

방화벽이 켜져 있으면 한 번만: `sudo ufw allow 8282`

## 원격 서버로 보내기·가져오기 (SSH/SFTP)

웹 화면 상단 **🛰 원격 서버**에서 다른 리눅스 서버를 등록하고, 보관함 ↔ 원격 서버로 파일·폴더를 옮긴다.

- **서버 등록**: 주소, 포트, 계정 + 비밀번호 또는 SSH 키(이 서버의 키 파일 경로 / 본문 붙여넣기).
  등록 때 접속을 확인하고 서버 호스트 키 지문을 기록한다. 이후 지문이 바뀌면 접속을 거부한다.
- **보내기**: 보관함 카드의 `원격 전송` 버튼 → 원격 폴더를 골라 `이 폴더로 보내기`. 폴더는 `폴더명/상대경로` 구조로 보낸다.
- **가져오기**: 🛰 원격 서버 → 원격 폴더 탐색 → `가져오기`. 폴더는 폴더 한 건으로 보관함에 들어온다.
- **진행/이어받기**: 원격 전송 현황에 진행률·속도·남은 시간이 표시된다. 중단·실패 후 같은 대상을 다시 시작하면
  `.wifi_fast.part` / `.fetch_*.part` 임시 파일 크기만큼 건너뛰고 이어서 전송한다. 이미 완성된 파일은 건너뛴다.
- **보안 주의**: 비밀번호·키는 저장 폴더의 `.wifi_fast_secret.key`(0600)로 암호화해 DB에 저장하고 API로 다시 내려주지 않는다.
  웹 화면 자체에는 인증이 없으므로 같은 망의 누구나 등록된 서버로 전송을 시작할 수 있다. 입력 순간 비밀번호는 http 평문이다.
- 임시 파일 정리: `.fetch_*.part` 는 7일 지나면 정리 대상이다(`remote_transfer.purge_stale_parts`).

## CLI·API

브라우저 없이 서버끼리 주고받을 수 있다. 다른 서버에는 python3 만 있으면 된다(설치 불필요).

```bash
# 1) 클라이언트 스크립트를 서버에서 바로 받는다
curl -O http://localhost:8282/api/cli.py

# 2) 사용
python3 cli.py ls                           # 보관함 목록 (b번호=폴더, f번호=파일)
python3 cli.py get gemma4_cp3 -o ./models   # 폴더 → ./models/gemma4_cp3/ 아래 폴더 구조 그대로
python3 cli.py get gemma4_cp3 --zip         # zip 하나로 받기
python3 cli.py get b1 f7                    # 번호로 여러 개
python3 cli.py put ./final_adapter          # 폴더를 폴더로 올리기
python3 cli.py put ./big.bin                # 파일 올리기
```

- 폴더는 파일별로 받아서 **끊겨도 같은 명령을 다시 실행하면 이어받기**가 되고, 이미 받은 파일은 건너뛴다(동시 4개).
- 서버 주소는 `--url` 또는 환경변수 `WIFI_FAST_URL`.
- 업로드도 이어서 가능하다. 일시적 서버 오류(5xx)는 자동 재시도한다.

스크립트 없이 curl/wget 만 쓸 때:

```bash
# 이름으로 받기 (같은 이름이 여럿이면 최신). -L 필수
curl -L -OJ http://localhost:8282/api/files/by-name/report.pdf/download
curl -L -OJ http://localhost:8282/api/bundles/by-name/gemma4_cp3/download   # zip

# 번호로 받기, 이어받기(-C -)는 낱개 파일만 가능
curl -C - -OJ http://localhost:8282/api/files/12/download
curl -OJ http://localhost:8282/api/bundles/3/download

# 목록(JSON)과 크기만 조회
curl -s http://localhost:8282/api/bundles
curl -sI http://localhost:8282/api/files/12/download
```

### 번호(id)로 조회·받기·올리기 API

보관함의 모든 항목은 **번호**를 가진다. 파일은 `f12`, 폴더는 `b3`.

| 용도 | 호출 |
|---|---|
| 통합 목록 | `GET /api/items` (`?kind=file` 또는 `?kind=bundle`, `?q=이름`, `?limit=`) |
| 상세 | `GET /api/items/b3` (폴더이면 안의 파일 목록과 각각의 `download_url`) |
| 받기 | `GET /api/items/b3/download` → 307 이동, `curl -L -OJ` (폴더는 zip) |
| 파일 올리기 | `PUT /api/files/upload?name=big.bin` (본문 그대로, 호출 한 번) |
| 폴더 만들기 | `POST /api/bundles/init` `{"name","file_count","total_size"}` → `bundle_id` |
| 폴더에 파일 올리기 | `PUT /api/bundles/{bundle_id}/upload?rel_path=sub/a.bin` (같은 경로 재업로드는 덮어쓰기) |
| 폴더 마무리 | `POST /api/bundles/{bundle_id}/complete` |
| 삭제 | `DELETE /api/files/{id}` , `DELETE /api/bundles/{id}` |
| 실시간 알림 | `GET /api/events` (SSE) |

```bash
# 목록 보고 → 번호로 받기
curl -s http://localhost:8282/api/items | python3 -m json.tool | head -30
curl -L -OJ http://localhost:8282/api/items/b1/download

# 파일 한 번에 올리기 (응답의 sha256 으로 무결성 확인)
curl -T big.bin "http://localhost:8282/api/files/upload?name=big.bin"

# 폴더를 curl 만으로 올리기
BID=$(curl -s -X POST http://localhost:8282/api/bundles/init -H 'Content-Type: application/json' \
      -d '{"name":"mydir","file_count":2,"total_size":12345}' | python3 -c "import sys,json;print(json.load(sys.stdin)['bundle_id'])")
curl -T a.txt     "http://localhost:8282/api/bundles/$BID/upload?rel_path=a.txt"
curl -T sub/b.bin "http://localhost:8282/api/bundles/$BID/upload?rel_path=sub/b.bin"
curl -X POST      "http://localhost:8282/api/bundles/$BID/complete"
```

- 한 번에 올리기(PUT)는 호출이 간단한 대신 **이어받기가 없다**. 수십 GB 파일이거나 불안정한 망이면 청크 방식(CLI `put` 또는 `/api/upload/*`)을 쓴다.
- 업로드 도중 연결이 끊기면 서버가 반쯤 쓴 파일을 자동으로 지운다.
- 화면은 SSE 로 변경을 바로 받으므로, 다른 곳에서 올리거나 지워도 새로고침 없이 목록이 갱신된다.

API 문서는 `http://localhost:8282/api/docs` 에서 볼 수 있다.

### 전송 기록

- 보관함 목록에 보낸 PC의 IP·브라우저, 업로드 평균 속도, 다운로드 횟수가 표시된다.
- "전송 기록" 카드에 업로드 시작·재개·완료·취소, 다운로드, 삭제가 접속 IP, 같은 망 여부, 전송량, 소요 시간, 속도와 함께 남는다.
- 같은 망 여부는 접속 IP가 서버 LAN 인터페이스와 같은 서브넷인지로 판단한다.
- 브라우저는 와이파이 이름(SSID)이나 신호 세기를 서버에 알려주지 않는다. Chrome 계열은 추정 회선 정보(`navigator.connection`)만 제공하며 `X-Client-Net` 헤더로 함께 기록된다.
- 로그 API: `GET /api/files/logs?limit=200`. DB 테이블 `access_logs`.

## 동작 원리

- 브라우저가 파일을 16MB 청크로 잘라 6개씩 병렬 PUT
- 서버는 미리 빈 파일을 만들어 두고 청크를 해당 위치에 바로 씀 (합치기 없음)
- 받은 청크 번호를 SQLite에 기록 → 끊겨도 같은 파일을 다시 올리면 빠진 청크만 전송
- 다운로드는 Range 헤더 지원 스트리밍 (브라우저 이어받기 가능)
- 같은 이름 파일은 `이름 (1).ext` 식으로 자동 번호
- **폴더**: 폴더를 끌어다 놓거나 "폴더 선택"으로 올리면 보관함에 폴더 한 건으로 보인다.
  서버에는 파일이 개별로 저장되고(이어받기는 파일·청크 단위), 내려받을 때는 zip 하나로 스트리밍한다.
  압축은 하지 않고 묶기만 해서(모델 가중치는 압축 효과가 거의 없음) 빠르고 서버 메모리를 쓰지 않는다.
  폴더를 펼치면 안의 파일을 하나씩 받을 수도 있다. 삭제는 폴더 단위.

## 설정

| 변수 | 기본값 | 설명 |
|---|---|---|
| `WIFI_FAST_STORAGE` | 프로젝트의 `storage/` | 파일 저장 폴더 |
| `WIFI_FAST_CHUNK_SIZE` | `16777216` (16MB) | 청크 크기 |
| `WIFI_FAST_PORT` | `8282` | 포트 |
| `WIFI_FAST_DB` | 저장 폴더의 `wifi_fast.db` | SQLite 위치 |

## 보안

인증이 없다. 신뢰하는 내부망에서만 사용할 것.

## 개발

```bash
./dev.sh   # 백엔드 8282 (자동 재시작) + 프론트 5173 (핫리로드)
```

### 구조

```
backend/app/main.py            FastAPI 앱, 정적 파일 서빙
backend/app/routers/upload.py  업로드 세션·청크·완료
backend/app/routers/files.py   목록·다운로드·삭제
backend/app/routers/bundles.py 폴더 만들기·완료·zip 스트리밍·삭제
backend/app/routers/items.py   번호(f12/b3) 통합 목록·상세·받기
backend/app/events.py          SSE 실시간 알림
backend/app/services/storage.py 디스크 쓰기
cli/wifi_fast.py               다른 서버용 명령행 클라이언트 (/api/cli.py 로 배포)
frontend/src/upload/chunkUploader.ts 청크 병렬 업로더
frontend/src/upload/bundleUploader.ts 폴더 업로더
frontend/src/components/       화면 (업로드·업로드 현황·보관함·전송 기록)
```

### 사용 기술

FastAPI · uvicorn · SQLite · paramiko(SFTP) / React 19 · Vite · TypeScript — 백엔드 하나가 API 와 빌드된 화면을 함께 서빙한다.
