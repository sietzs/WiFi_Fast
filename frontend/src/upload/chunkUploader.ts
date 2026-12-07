// 청크 분할·병렬 전송·재시도·이어받기를 담당하는 핵심 로직

import { api, putChunk, type StoredFile } from '../api/client'

export type UploadProgress = {
  uploadedBytes: number // 지금까지 서버에 도달한 바이트
  totalBytes: number
  speedBps: number // 최근 몇 초간 평균 속도
  etaSec: number
}

export type UploaderOptions = {
  concurrency?: number // 동시에 보낼 청크 수 (기본 6)
  bundleId?: number // 폴더 안의 파일이면 폴더 번호
  relPath?: string // 폴더 안에서의 상대 경로
  maxRetries?: number // 청크 실패 시 재시도 횟수 (기본 3)
  onProgress?: (p: UploadProgress) => void
  onResumed?: (receivedChunks: number) => void // 이어받기로 시작했을 때 알림
}

/** 파일 하나를 청크로 나눠 업로드한다. 성공하면 서버 파일 정보를 돌려준다. */
export async function uploadFile(
  file: File,
  signal: AbortSignal,
  opts: UploaderOptions = {},
): Promise<StoredFile | null> {
  const concurrency = opts.concurrency ?? 6
  const maxRetries = opts.maxRetries ?? 3

  // 1) 세션 시작 (서버가 미완료 세션을 찾으면 이어받기)
  const init = await api.initUpload(file.name, file.size, opts.bundleId, opts.relPath)
  // 폴더 이어받기: 서버에 이미 완료된 파일이면 보낼 것이 없다
  if (init.done) {
    opts.onProgress?.({ uploadedBytes: file.size, totalBytes: file.size, speedBps: 0, etaSec: 0 })
    return null
  }
  const chunkSize = init.chunk_size
  const received = new Set(init.received)
  if (init.resumed) opts.onResumed?.(received.size)

  // 2) 아직 안 보낸 청크 번호 큐
  const queue: number[] = []
  for (let i = 0; i < init.total_chunks; i++) if (!received.has(i)) queue.push(i)

  // 3) 진행률 계산. 완료된 청크 바이트 + 전송 중인 청크들의 부분 바이트
  let doneBytes = received.size * chunkSize
  if (received.has(init.total_chunks - 1)) {
    // 마지막 청크는 작을 수 있으므로 보정
    doneBytes -= chunkSize - (file.size - (init.total_chunks - 1) * chunkSize)
  }
  const inflight = new Map<number, number>()
  const samples: { t: number; b: number }[] = [] // 속도 계산용 최근 기록

  const report = () => {
    let partial = 0
    for (const v of inflight.values()) partial += v
    const uploaded = Math.min(file.size, doneBytes + partial)
    const now = performance.now()
    samples.push({ t: now, b: uploaded })
    while (samples.length > 2 && now - samples[0].t > 3000) samples.shift() // 최근 3초만 사용
    const first = samples[0]
    const dt = (now - first.t) / 1000
    const speed = dt > 0.2 ? (uploaded - first.b) / dt : 0
    const eta = speed > 0 ? (file.size - uploaded) / speed : Infinity
    opts.onProgress?.({ uploadedBytes: uploaded, totalBytes: file.size, speedBps: speed, etaSec: eta })
  }

  // 4) 워커: 큐에서 번호를 꺼내 보내고, 실패하면 재시도
  let firstError: Error | null = null
  const worker = async () => {
    while (queue.length > 0 && !signal.aborted && !firstError) {
      const idx = queue.shift()!
      const start = idx * chunkSize
      const blob = file.slice(start, Math.min(start + chunkSize, file.size)) // 메모리에 올리지 않음
      let attempt = 0
      for (;;) {
        try {
          await putChunk(init.upload_id, idx, blob, (loaded) => { inflight.set(idx, loaded); report() }, signal)
          inflight.delete(idx)
          doneBytes += blob.size
          report()
          break
        } catch (e) {
          inflight.delete(idx)
          if (signal.aborted) return
          attempt++
          if (attempt > maxRetries) { firstError = e as Error; return }
          await new Promise((r) => setTimeout(r, 500 * attempt)) // 점점 길게 대기 후 재시도
        }
      }
    }
  }
  await Promise.all(Array.from({ length: concurrency }, worker))

  if (signal.aborted) throw new DOMException('aborted', 'AbortError')
  if (firstError) throw firstError

  // 5) 완료 처리 → 파일 목록 등록
  return api.completeUpload(init.upload_id)
}
