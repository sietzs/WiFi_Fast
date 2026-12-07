// 폴더 업로드: 폴더를 만들고 안의 파일을 올린 뒤 완료 처리한다.
// 파일은 서버에 개별로 저장되므로, 끊겨도 파일·청크 단위로 이어받기가 된다.

import { api } from '../api/client'
import { uploadFile, type UploadProgress } from './chunkUploader'

// 폴더 안의 파일 하나: 실제 File 과 폴더 안 상대 경로 (예: adapter/model.safetensors)
export type BundleEntry = { file: File; relPath: string }

export type BundleOptions = {
  fileConcurrency?: number // 동시에 올리는 파일 수 (기본 2)
  chunkConcurrency?: number // 파일당 동시 청크 수 (기본 3) → 합계 6, 브라우저 연결 한도에 맞춤
  onProgress?: (p: UploadProgress) => void
  onResumed?: () => void
}

export async function uploadBundle(
  name: string,
  entries: BundleEntry[],
  signal: AbortSignal,
  opts: BundleOptions = {},
): Promise<void> {
  const fileConc = opts.fileConcurrency ?? 2
  const chunkConc = opts.chunkConcurrency ?? 3
  const totalBytes = entries.reduce((s, e) => s + e.file.size, 0)

  // 1) 폴더 만들기 (같은 이름·파일 수·크기의 미완료 폴더가 있으면 재사용 = 이어받기)
  const init = await api.initBundle(name, entries.length, totalBytes)
  if (init.resumed) opts.onResumed?.()

  // 2) 진행률: 파일별 전송 바이트를 합산하고 최근 3초로 속도 계산
  const doneOf = new Array<number>(entries.length).fill(0)
  const samples: { t: number; b: number }[] = []
  const report = () => {
    const uploaded = doneOf.reduce((a, b) => a + b, 0)
    const now = performance.now()
    samples.push({ t: now, b: uploaded })
    while (samples.length > 2 && now - samples[0].t > 3000) samples.shift()
    const dt = (now - samples[0].t) / 1000
    const speed = dt > 0.2 ? (uploaded - samples[0].b) / dt : 0
    const eta = speed > 0 ? (totalBytes - uploaded) / speed : Infinity
    opts.onProgress?.({ uploadedBytes: uploaded, totalBytes, speedBps: speed, etaSec: eta })
  }
  report()

  // 3) 파일 업로드. 하나라도 실패하면 나머지도 중단한다
  const inner = new AbortController()
  const onOuterAbort = () => inner.abort()
  signal.addEventListener('abort', onOuterAbort, { once: true })
  let firstError: Error | null = null
  let next = 0

  const worker = async () => {
    while (!inner.signal.aborted) {
      const i = next++
      if (i >= entries.length) return
      const e = entries[i]
      try {
        await uploadFile(e.file, inner.signal, {
          concurrency: chunkConc,
          bundleId: init.bundle_id,
          relPath: e.relPath,
          onProgress: (p) => {
            doneOf[i] = p.uploadedBytes
            report()
          },
        })
        doneOf[i] = e.file.size
        report()
      } catch (err) {
        if (!firstError && (err as Error).name !== 'AbortError') firstError = err as Error
        inner.abort()
        return
      }
    }
  }

  try {
    await Promise.all(Array.from({ length: fileConc }, worker))
  } finally {
    signal.removeEventListener('abort', onOuterAbort)
  }
  if (signal.aborted) throw new DOMException('aborted', 'AbortError')
  if (firstError) throw firstError

  // 4) 완료 처리 → 보관함에 폴더로 공개
  await api.completeBundle(init.bundle_id)
}
