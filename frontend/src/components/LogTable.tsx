import { useLayoutEffect, useRef, useState } from 'react'
import { api, type AccessLog } from '../api/client'
import { avgSpeed, formatBytes, localTime } from '../utils/format'
import { useFitCount } from '../hooks/useFitCount'
import { useConfirm } from './ConfirmProvider'
import Pager, { pageCount } from './Pager'

type Props = { logs: AccessLog[]; onRefresh: () => void }

const ACTION: Record<AccessLog['action'], { label: string; cls: string }> = {
  // 시작·재개 기록은 서버가 더 이상 남기지 않고, 완료/실패 같은 결과만 보여준다
  upload_start: { label: '업로드 시작', cls: 'waiting' },
  upload_resume: { label: '업로드 재개', cls: 'waiting' },
  upload_done: { label: '업로드 완료', cls: 'done' },
  upload_cancel: { label: '업로드 취소', cls: 'canceled' },
  download: { label: '다운로드 완료', cls: 'uploading' },
  delete: { label: '삭제', cls: 'canceled' },
  bundle_start: { label: '폴더 시작', cls: 'waiting' },
  bundle_done: { label: '폴더 업로드 완료', cls: 'done' },
  bundle_download: { label: '폴더 다운로드 완료', cls: 'uploading' },
  bundle_delete: { label: '폴더 삭제', cls: 'canceled' },
  remote_send: { label: '원격 전송 완료', cls: 'done' },
  remote_fetch: { label: '원격 수신 완료', cls: 'done' },
  remote_send_fail: { label: '원격 전송 실패', cls: 'error' },
  remote_fetch_fail: { label: '원격 수신 실패', cls: 'error' },
}

/** 기록의 표시 이름·색: 다운로드가 중간에 끊긴 기록은 '실패'로 보여준다 */
function describe(l: AccessLog): { label: string; cls: string } {
  const base = ACTION[l.action] ?? { label: l.action, cls: 'waiting' }
  if ((l.action === 'download' || l.action === 'bundle_download') && /aborted/.test(l.detail ?? '')) {
    return { label: l.action === 'download' ? '다운로드 실패' : '폴더 다운로드 실패', cls: 'error' }
  }
  return base
}

// 기록 종류 필터
const KINDS = { all: '전체', up: '업로드', down: '다운로드', remote: '원격', fail: '실패만' } as const
type Kind = keyof typeof KINDS
const kindOk = (l: AccessLog, k: Kind) =>
  k === 'all' ||
  (k === 'up' && /^(upload_|bundle_start|bundle_done)/.test(l.action)) ||
  (k === 'down' && /download/.test(l.action)) ||
  (k === 'remote' && l.action.startsWith('remote_')) ||
  (k === 'fail' && describe(l).cls === 'error')

/** 전송 기록: 한 줄씩. 칸이 모자라면 줄바꿈하며 가로 스크롤은 만들지 않는다. */
export default function LogTable({ logs: allLogs, onRefresh }: Props) {
  const [kind, setKind] = useState<Kind>('all')
  const logs = kind === 'all' ? allLogs : allLogs.filter((l) => kindOk(l, kind))
  const [page, setPage] = useState(1) // 현재 페이지 (10개씩)
  const [sel, setSel] = useState<Set<number>>(new Set()) // 체크한 기록 번호 (페이지를 넘겨도 유지)
  const [busy, setBusy] = useState(false)
  const confirm = useConfirm()
  const lastIdx = useRef<number | null>(null) // Shift 범위 선택용
  const [compact, setCompact] = useState(false) // 카드 폭이 좁으면 한 기록을 2줄로 배치
  const [bodyRef, per, bodyEl] = useFitCount({ itemH: compact ? 56 : 36, max: 40 }) // 화면 높이에 맞춰 줄 수 결정
  useLayoutEffect(() => {
    if (!bodyEl) return
    const ro = new ResizeObserver(() => setCompact(bodyEl.clientWidth < 640))
    ro.observe(bodyEl)
    return () => ro.disconnect()
  }, [bodyEl])
  const curPage = Math.min(page, pageCount(logs.length, per))
  const pageLogs = logs.slice((curPage - 1) * per, curPage * per)

  // 목록에서 이미 사라진 기록은 선택에서 뺀다
  const alive = new Set(logs.map((l) => l.id))
  const selected = [...sel].filter((id) => alive.has(id))
  const pageIds = pageLogs.map((l) => l.id)
  const allOnPage = pageIds.length > 0 && pageIds.every((id) => sel.has(id))

  const toggle = (idx: number, shift: boolean) => {
    // 범위는 상태 갱신 함수 밖에서 먼저 계산한다 (갱신 시점에는 lastIdx 가 이미 바뀌어 있을 수 있음)
    const from = shift && lastIdx.current != null ? lastIdx.current : idx
    const [a, b] = [Math.min(from, idx), Math.max(from, idx)]
    const ids = pageLogs.slice(a, b + 1).map((l) => l.id)
    const on = !sel.has(pageLogs[idx].id)
    setSel((prev) => {
      const n = new Set(prev)
      ids.forEach((id) => (on ? n.add(id) : n.delete(id)))
      return n
    })
    lastIdx.current = idx
  }
  const togglePage = () =>
    setSel((prev) => {
      const n = new Set(prev)
      pageIds.forEach((id) => (allOnPage ? n.delete(id) : n.add(id)))
      return n
    })

  const removeSelected = async () => {
    if (!selected.length) return
    if (!(await confirm({ title: '전송 기록 삭제', danger: true, confirmText: `${selected.length}건 삭제`,
      message: <>선택한 전송 기록 <b>{selected.length}건</b>을 삭제할까요?<br />보관함의 파일은 그대로입니다. 삭제한 기록은 되돌릴 수 없습니다.</> }))) return
    setBusy(true)
    try {
      await api.deleteLogs({ ids: selected })
      setSel(new Set())
      onRefresh()
    } finally {
      setBusy(false)
    }
  }
  const removeAll = async () => {
    if (!allLogs.length) return
    if (!(await confirm({ title: '전송 기록 전체 삭제', danger: true, confirmText: '전체 삭제',
      message: <>전송 기록 <b>{allLogs.length}건 전체</b>를 삭제할까요?<br />보관함의 파일은 그대로입니다. 삭제한 기록은 되돌릴 수 없습니다.</> }))) return
    setBusy(true)
    try {
      await api.deleteLogs({ all: true })
      setSel(new Set())
      onRefresh()
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card fitcard">
      <div className="card-head">
        <h2>📋 전송 기록 <span className="count">최근 {allLogs.length}건</span></h2>
        <div className="toolbar">
          <select className="select" aria-label="기록 종류" value={kind} onChange={(e) => { setKind(e.target.value as Kind); setPage(1) }}>
            {(Object.keys(KINDS) as Kind[]).map((k) => <option key={k} value={k}>{KINDS[k]}</option>)}
          </select>
          <label className="check-all" title="이 페이지의 기록을 모두 선택/해제">
            <input type="checkbox" checked={allOnPage} onChange={togglePage} disabled={!pageIds.length} /> 페이지 선택
          </label>
          <button className="btn sm danger" disabled={!selected.length || busy} onClick={removeSelected}>
            선택 삭제{selected.length ? ` (${selected.length})` : ''}
          </button>
          <button className="btn sm danger" disabled={!allLogs.length || busy} onClick={removeAll}>전체 삭제</button>
          <button className="btn sm" onClick={onRefresh}>새로고침</button>
        </div>
      </div>
      <div className={`card-body slips fit${compact ? ' compact' : ''}`} ref={bodyRef}>
        {logs.length === 0 && <div className="empty">{allLogs.length ? '이 종류의 기록이 없습니다' : '기록이 없습니다'}</div>}
        {pageLogs.map((l, idx) => {
          const a = describe(l)
          const bytes = l.bytes ?? l.size
          return (
            <div className={`slip${sel.has(l.id) ? ' picked' : ''}`} key={l.id} title={l.detail ?? ''}
              onClick={(e) => toggle(idx, e.shiftKey)}>
              <input type="checkbox" checked={sel.has(l.id)} readOnly />
              <span className="when" title={localTime(l.at, true)}>{localTime(l.at)}</span>
              <span className={`status-pill ${a.cls}`}>{a.label}</span>
              <span className="what" title={l.file_name ?? ''}>{l.file_name ?? '-'}</span>
              <span className="amount">
                {bytes != null ? formatBytes(bytes) : '-'}
                {l.bytes != null && l.duration_ms ? <> · {avgSpeed(l.bytes, l.duration_ms)}</> : null}
              </span>
              <span className="who" title={l.user_agent}>
                {l.client_ip}{' '}
                <span className={`status-pill ${l.same_subnet ? 'done' : 'error'}`}>{l.same_subnet ? '같은 망' : '외부'}</span>
              </span>
            </div>
          )
        })}
      </div>
      <Pager page={curPage} total={logs.length} size={per} onChange={setPage} />
    </section>
  )
}
