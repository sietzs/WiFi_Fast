"""서버 → 브라우저 실시간 알림 (SSE, Server-Sent Events).

보관함에 변화가 생기면(업로드 완료, 다운로드, 삭제 등) 접속 중인 모든 화면에 알려서
새로고침 없이 목록이 갱신되게 한다. 서버 프로세스 하나(워커 1개) 기준의 단순한 구조다.
"""
import asyncio
import json
from collections.abc import AsyncIterator

# 접속 중인 화면마다 대기열 하나씩
_subscribers: set[asyncio.Queue] = set()

KEEPALIVE_SEC = 15  # 이 시간 동안 이벤트가 없으면 연결 유지용 신호를 보낸다


def publish(payload: dict) -> None:
    """모든 접속 화면에 변경을 알린다. 대기열이 꽉 찬 화면은 건너뛴다.
    화면은 이벤트를 받으면 목록 전체를 다시 읽으므로 일부 누락은 문제가 없다."""
    for q in list(_subscribers):
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


async def stream() -> AsyncIterator[str]:
    """SSE 본문을 만든다. 연결이 끊기면 generator 가 닫히며 구독이 정리된다."""
    q: asyncio.Queue = asyncio.Queue(maxsize=100)
    _subscribers.add(q)
    try:
        # 연결·재연결 직후 한 번 보내, 끊겨 있던 동안의 변화를 화면이 따라잡게 한다
        yield "retry: 3000\nevent: hello\ndata: {}\n\n"
        while True:
            try:
                item = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_SEC)
                yield f"event: changed\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            except asyncio.TimeoutError:
                yield ": ping\n\n"
    finally:
        _subscribers.discard(q)


def subscriber_count() -> int:
    return len(_subscribers)
