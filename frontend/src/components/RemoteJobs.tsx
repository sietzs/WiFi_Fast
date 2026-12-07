import { useState } from 'react'
import { api, type RemoteJob } from '../api/client'
import { useFitCount } from '../hooks/useFitCount'
import Pager, { pageCount } from './Pager'
import { formatBytes, formatEta, formatSpeed } from '../utils/format'

type Props = { jobs: RemoteJob[]; onChanged: () => void; onFetch: () => void /* 원격 서버 창 열기 (가져오기) */ }

const LABEL: Record<RemoteJob['state'], string> = {
  queued: '대기', running: '전송 중', done: '완료', error: '실패', canceled: '중단됨',
}
const CLS: Record<RemoteJob['state'], string> = {
  queued: 'waiting', running: 'uploading', done: 'done', error: 'error', canceled: 'canceled',
}

/** 원격 전송 현황: 보내기·가져오기 작업의 진행률과 속도 */
export default function RemoteJobs({ jobs, onChanged, onFetch }: Props) {
  const [page, setPage] = useState(1)
  const [bodyRef, per] = useFitCount({ itemH: 120, gap: 10, max: 5 })
  const cur = Math.min(page, pageCount(jobs.length, per))
  const shownJobs = jobs.slice((cur - 1) * per, cur * per)
  const active = jobs.filter((j) => j.state === 'running' || j.state === 'queued').length
  return (
    <section className="card fitcard grow">
      <div className="card-head">
        <h2>🛰 원격 전송 <span className="count">{active}건 진행</span></h2>
        <div className="toolbar">
          <button className="btn sm" onClick={onFetch}>가져오기…</button>
          <button className="btn sm" disabled={jobs.length === active}
            onClick={async () => { await api.clearRemoteJobs(); onChanged() }}>완료 정리</button>
        </div>
      </div>
      <div className="card-body fit" ref={bodyRef}>
        {jobs.length === 0 && (
          <div className="empty">원격 전송이 없습니다.<br />보관함 항목의 '원격 전송'으로 보내거나, '가져오기…'로 다른 서버의 파일을 받아 오세요.</div>
        )}
        {shownJobs.map((j) => {
          const pct = j.total_bytes ? Math.min(100, (j.done_bytes / j.total_bytes) * 100) : j.state === 'done' ? 100 : 0
          return (
            <div className="ticket" key={j.id}>
              <div className="ticket-top">
                <span className="name" title={j.label}>{j.direction === 'send' ? '📤' : '📥'} {j.label}</span>
                <span className="top-right">
                  <span className={`status-pill ${CLS[j.state]}`}>{LABEL[j.state]}</span>
                  {(j.state === 'running' || j.state === 'queued') && (
                    <button className="btn sm danger" onClick={async () => { await api.cancelRemoteJob(j.id); onChanged() }}>중단</button>
                  )}
                </span>
              </div>
              <div className="size">
                {j.direction === 'send' ? '보관함 → ' : ''}{j.host}{j.direction === 'fetch' ? ' → 보관함' : ''} · {formatBytes(j.total_bytes)}
                {j.files_total > 1 && <> · 파일 {j.files_done}/{j.files_total}</>}
              </div>
              <div className="road">
                <div className="fill" style={{ width: `${pct}%` }} />
                <span className={`rider ${j.state === 'running' ? 'bump' : ''}`} style={{ left: `${pct}%` }}>🛵</span>
                <span className="flag">🏁</span>
              </div>
              <div className="ticket-stats">
                <span><b>{pct.toFixed(1)}%</b> · {formatBytes(j.done_bytes)} / {formatBytes(j.total_bytes)}</span>
                {j.state === 'running' && (
                  <span><b>{formatSpeed(j.speed_bps)}</b>{j.eta_sec != null && <> · {formatEta(j.eta_sec)}</>}</span>
                )}
              </div>
              {j.error ? (
                <div className="error-msg" title={j.error}>⚠ {j.error}</div>
              ) : (j.state === 'error' || j.state === 'canceled') ? (
                <div className="hint-line">같은 대상을 다시 시작하면 이어서 전송합니다.</div>
              ) : null}
            </div>
          )
        })}
      </div>
      <Pager page={cur} total={jobs.length} size={per} onChange={setPage} />
    </section>
  )
}
