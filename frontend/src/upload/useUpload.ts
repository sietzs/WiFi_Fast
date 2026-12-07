// 여러 파일/폴더의 업로드 상태를 관리하는 React 훅

import { useCallback, useRef, useState } from 'react'
import { uploadFile, type UploadProgress } from './chunkUploader'
import { uploadBundle, type BundleEntry } from './bundleUploader'

export type UploadStatus = 'waiting' | 'uploading' | 'done' | 'error' | 'canceled'

export type UploadItem = {
  id: string
  label: string // 화면에 보이는 이름 (파일명 또는 폴더명)
  totalSize: number
  fileCount: number // 폴더이면 안에 든 파일 수, 단일 파일이면 1
  isBundle: boolean
  file?: File // 단일 파일일 때
  entries?: BundleEntry[] // 폴더일 때
  status: UploadStatus
  progress: UploadProgress
  resumed: boolean
  error?: string
}

// 동시에 업로드하는 항목 수. 항목마다 병렬 청크를 쓰므로 한 번에 하나씩 순서대로
const ITEM_CONCURRENCY = 1

export function useUpload(onDone: () => void) {
  const [items, setItems] = useState<UploadItem[]>([])
  const controllers = useRef(new Map<string, AbortController>())
  const running = useRef(0)
  const pending = useRef<UploadItem[]>([])

  const update = (id: string, patch: Partial<UploadItem>) =>
    setItems((prev) => prev.map((it) => (it.id === id ? { ...it, ...patch } : it)))

  // 대기열에서 다음 항목을 꺼내 시작
  const pump = useCallback(() => {
    while (running.current < ITEM_CONCURRENCY && pending.current.length > 0) {
      const item = pending.current.shift()!
      const ctrl = new AbortController()
      controllers.current.set(item.id, ctrl)
      running.current++
      update(item.id, { status: 'uploading' })
      const cb = {
        onProgress: (progress: UploadProgress) => update(item.id, { progress }),
        onResumed: () => update(item.id, { resumed: true }),
      }
      const run: Promise<unknown> = item.isBundle
        ? uploadBundle(item.label, item.entries!, ctrl.signal, cb)
        : uploadFile(item.file!, ctrl.signal, cb)
      run
        .then(() => { update(item.id, { status: 'done' }); onDone() })
        .catch((e: Error) =>
          update(item.id, e.name === 'AbortError'
            ? { status: 'canceled' }
            : { status: 'error', error: e.message }),
        )
        .finally(() => { running.current--; controllers.current.delete(item.id); pump() })
    }
  }, [onDone])

  const enqueue = useCallback((newItems: UploadItem[]) => {
    setItems((prev) => [...newItems, ...prev])
    pending.current.push(...newItems)
    pump()
  }, [pump])

  const base = (label: string, totalSize: number) => ({
    id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
    label,
    totalSize,
    status: 'waiting' as const,
    resumed: false,
    progress: { uploadedBytes: 0, totalBytes: totalSize, speedBps: 0, etaSec: Infinity },
  })

  /** 파일들을 개별 항목으로 대기열에 추가 */
  const add = useCallback((files: File[]) => {
    enqueue(files.map((file) => ({
      ...base(file.name, file.size), fileCount: 1, isBundle: false, file,
    })))
  }, [enqueue])

  /** 폴더 하나를 폴더 항목으로 대기열에 추가 */
  const addBundle = useCallback((name: string, entries: BundleEntry[]) => {
    const size = entries.reduce((s, e) => s + e.file.size, 0)
    enqueue([{ ...base(name, size), fileCount: entries.length, isBundle: true, entries }])
  }, [enqueue])

  /** 전송 중 취소 (서버 세션은 남겨 두어 나중에 이어받기 가능) */
  const cancel = useCallback((id: string) => {
    controllers.current.get(id)?.abort()
    pending.current = pending.current.filter((it) => it.id !== id)
    setItems((prev) => prev.map((it) => it.id === id && it.status === 'waiting' ? { ...it, status: 'canceled' } : it))
  }, [])

  /** 실패·취소한 항목 다시 시도 (서버에 남은 청크·파일은 건너뜀) */
  const retry = useCallback((id: string) => {
    setItems((prev) => {
      const it = prev.find((x) => x.id === id)
      if (it) { pending.current.push({ ...it, status: 'waiting', error: undefined }) }
      return prev.map((x) => x.id === id ? { ...x, status: 'waiting', error: undefined } : x)
    })
    setTimeout(pump, 0)
  }, [pump])

  /** 완료·취소 목록 정리 */
  const clearFinished = useCallback(() => {
    setItems((prev) => prev.filter((it) => it.status === 'uploading' || it.status === 'waiting'))
  }, [])

  return { items, add, addBundle, cancel, retry, clearFinished }
}
