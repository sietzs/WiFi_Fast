import { useState } from 'react'
import { useFitCount } from '../hooks/useFitCount'
import type { UploadItem } from '../upload/useUpload'
import Pager, { pageCount } from './Pager'
import { formatBytes, formatEta, formatSpeed } from '../utils/format'

type Props = {
  items: UploadItem[]
  onCancel: (id: string) => void
  onRetry: (id: string) => void
  onClear: () => void
}

const LABEL: Record<UploadItem['status'], string> = {
  waiting: '대기 중',
  uploading: '업로드 중',
  done: '완료',
  error: '실패',
  canceled: '취소됨',
}

/** 업로드 현황: 파일마다 도로 진행바 + 속도/남은 시간 */
export default function UploadList({ items, onCancel, onRetry, onClear }: Props) {
  const [page, setPage] = useState(1)
  const [bodyRef, per] = useFitCount({ itemH: 120, gap: 10, max: 5 })
  const cur = Math.min(page, pageCount(items.length, per))
  const shownItems = items.slice((cur - 1) * per, cur * per)
  // 비어 있어도 카드를 남겨 안내한다 (화면 배치가 흔들리거나 빈 공간이 생기지 않게)
  const active = items.filter((i) => i.status === 'uploading' || i.status === 'waiting').length
  return (
    <section className="card fitcard grow">
      <div className="card-head">
        <h2>🛵 업로드 현황 <span className="count">{active}건 진행</span></h2>
        <button className="btn sm" onClick={onClear} disabled={items.length === active}>완료 정리</button>
      </div>
      <div className="card-body fit" ref={bodyRef}>
        {items.length === 0 && <div className="empty">올리는 중인 파일이 없습니다.<br />파일을 놓으면 여기서 속도와 남은 시간을 볼 수 있어요.</div>}
        {shownItems.map((it) => {
          const pct = it.progress.totalBytes ? (it.progress.uploadedBytes / it.progress.totalBytes) * 100 : 0
          const shown = it.status === 'done' ? 100 : pct
          return (
            <div className="ticket" key={it.id}>
              <div className="ticket-top">
                <span className="name" title={it.label}>{it.isBundle ? '📁 ' : ''}{it.label}</span>
                <span className="top-right">
                  <span className={`status-pill ${it.status}`}>{LABEL[it.status]}</span>
                  {(it.status === 'uploading' || it.status === 'waiting') && (
                    <button className="btn sm danger" onClick={() => onCancel(it.id)}>취소</button>
                  )}
                  {(it.status === 'error' || it.status === 'canceled') && (
                    <button className="btn sm primary" onClick={() => onRetry(it.id)}>다시 시도</button>
                  )}
                </span>
              </div>
              <div className="size">
                {formatBytes(it.totalSize)}{it.isBundle && <> · 폴더 · 파일 {it.fileCount}개</>}
                {it.resumed && <span className="resumed-tag"> · 이어받기</span>}
              </div>
              <div className="road">
                <div className="fill" style={{ width: `${shown}%` }} />
                <span className={`rider ${it.status === 'uploading' ? 'bump' : ''}`} style={{ left: `${shown}%` }}>🛵</span>
                <span className="flag">🏁</span>
              </div>
              <div className="ticket-stats">
                <span><b>{shown.toFixed(1)}%</b> · {formatBytes(it.progress.uploadedBytes)} / {formatBytes(it.progress.totalBytes)}</span>
                {it.status === 'uploading' && (
                  <span><b>{formatSpeed(it.progress.speedBps)}</b> · {formatEta(it.progress.etaSec)}</span>
                )}
              </div>
              {it.error && <div className="error-msg" title={it.error}>⚠ {it.error}</div>}
            </div>
          )
        })}
      </div>
      <Pager page={cur} total={items.length} size={per} onChange={setPage} />
    </section>
  )
}
