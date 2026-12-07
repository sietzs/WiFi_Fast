import { useCallback, useEffect, useState } from 'react'
import { api, type AccessLog, type RemoteJob, type ServerInfo, type StoredBundle, type StoredFile } from './api/client'
import LogTable from './components/LogTable'
import DropZone, { readDrop } from './components/DropZone'
import HelpDialog from './components/HelpDialog'
import FileTable from './components/FileTable'
import UploadList from './components/UploadList'
import RemoteDialog, { type RemoteMode } from './components/RemoteDialog'
import RemoteJobs from './components/RemoteJobs'
import NetInfoDialog from './components/NetInfoDialog'
import { useUpload } from './upload/useUpload'
import { formatBytes, setServerOffset } from './utils/format'

export default function App() {
  const [info, setInfo] = useState<ServerInfo | null>(null)
  const [files, setFiles] = useState<StoredFile[]>([])
  const [bundles, setBundles] = useState<StoredBundle[]>([])
  const [logs, setLogs] = useState<AccessLog[]>([])
  const [live, setLive] = useState(false) // 실시간 알림 연결 여부
  const [jobs, setJobs] = useState<RemoteJob[]>([]) // 원격(SSH) 전송 작업
  const [remote, setRemote] = useState<RemoteMode | null>(null) // 원격 창 열림 상태
  const [showNet, setShowNet] = useState(false) // 내 연결 정보 창
  const [showHelp, setShowHelp] = useState(false) // CLI·도움말 창
  const [dragging, setDragging] = useState(false) // 파일을 화면 위로 끌고 있는 중
  const [notice, setNotice] = useState('') // 잠깐 보이는 안내 (예: 주소 복사)

  // 서버 파일 목록 갱신 (업로드 완료·삭제 후 호출)
  const refresh = useCallback(() => {
    api.listFiles().then(setFiles).catch(() => {})
    api.listBundles().then(setBundles).catch(() => {})
    api.info().then((i) => { setServerOffset(i.tz_offset_sec ?? 0); setInfo(i) }).catch(() => {})
    api.listLogs().then(setLogs).catch(() => {})
  }, [])

  const refreshJobs = useCallback(() => { api.remoteJobs().then(setJobs).catch(() => {}) }, [])

  const upload = useUpload(refresh)
  const busy = upload.items.some((i) => i.status === 'uploading') // 업로드 중 여부

  useEffect(() => { refresh(); refreshJobs() }, [refresh, refreshJobs])

  // 실시간 알림(SSE): 서버에서 보관함이 바뀌면 새로고침 없이 목록을 다시 읽는다.
  // 이벤트가 몰릴 수 있어(예: 파일 수십 개를 연달아 받을 때) 0.3초 모아서 한 번만 갱신한다.
  useEffect(() => {
    let timer: number | undefined
    const schedule = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(refresh, 300)
    }
    const es = new EventSource('/api/events')
    es.onopen = () => setLive(true)
    es.onerror = () => setLive(false) // 끊기면 브라우저가 알아서 재연결한다
    es.addEventListener('hello', () => { schedule(); refreshJobs() }) // 연결·재연결 직후 한 번 동기화
    es.addEventListener('changed', (ev) => {
      // 원격 전송 진행 알림은 작업 목록만 가볍게 갱신하고, 완료되면 보관함도 다시 읽는다
      let type = ''
      try { type = JSON.parse((ev as MessageEvent).data).type ?? '' } catch { /* 일반 변경 알림 */ }
      if (type === 'remote_job') refreshJobs()
      else if (type === 'remote_hosts') return
      else schedule()
    })
    return () => {
      es.close()
      window.clearTimeout(timer)
    }
  }, [refresh, refreshJobs])

  // 화면 어디에 놓아도 업로드: 파일을 끌고 들어오면 안내막을 띄우고, 놓으면 드롭존과 같은 방식으로 올린다
  const { add, addBundle } = upload
  useEffect(() => {
    let depth = 0 // 자식 요소를 지날 때마다 enter/leave 가 쌍으로 와서 깊이로 센다
    const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes('Files')
    const enter = (e: DragEvent) => { if (hasFiles(e)) { depth++; setDragging(true) } }
    const leave = (e: DragEvent) => { if (hasFiles(e) && --depth <= 0) { depth = 0; setDragging(false) } }
    const over = (e: DragEvent) => { if (hasFiles(e)) e.preventDefault() }
    const drop = (e: DragEvent) => {
      if (!hasFiles(e) || !e.dataTransfer) return
      e.preventDefault()
      depth = 0
      setDragging(false)
      readDrop(e.dataTransfer, add, addBundle)
    }
    window.addEventListener('dragenter', enter)
    window.addEventListener('dragleave', leave)
    window.addEventListener('dragover', over)
    window.addEventListener('drop', drop)
    return () => {
      window.removeEventListener('dragenter', enter)
      window.removeEventListener('dragleave', leave)
      window.removeEventListener('dragover', over)
      window.removeEventListener('drop', drop)
    }
  }, [add, addBundle])

  const flash = (m: string) => { setNotice(m); window.setTimeout(() => setNotice(''), 2500) }
  const base = window.location.origin // 지금 연 주소 그대로 (localhost 로 열면 localhost)

  // 업로드 중 실수로 탭을 닫지 않도록 경고
  useEffect(() => {
    if (!busy) return
    const h = (e: BeforeUnloadEvent) => { e.preventDefault() }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [busy])

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">🛵 WiFi Fast <span className="badge">LAN 고속 파일 전송</span></div>
        {info ? (
          <div className="chips">
            <button className="chip clickable" title="클릭하면 주소를 복사합니다"
              onClick={() => { navigator.clipboard?.writeText(base).then(() => flash(`접속 주소를 복사했습니다: ${base}`), () => flash(base)) }}>
              접속 <b>{base}</b>
            </button>
            <button className="chip clickable" onClick={() => setShowNet(true)} title="클릭: 내 연결 정보와 속도 측정">
              내 IP <b>{info.client_ip}</b>{' '}
              <span className={`status-pill ${info.same_subnet ? 'done' : 'error'}`}>{info.same_subnet ? '같은 망 · 고속' : '외부 망'}</span>
              <span className="chip-more">ⓘ</span>
            </button>
            <span className="chip gauge" title={`여유 ${formatBytes(info.disk_free)}`}>
              저장소 <b>{formatBytes(info.disk_total - info.disk_free)}</b> / {formatBytes(info.disk_total)}
              <i><em style={{ width: `${Math.max(1, ((info.disk_total - info.disk_free) / info.disk_total) * 100)}%` }} /></i>
              여유 {formatBytes(info.disk_free)}
            </span>
            <button className="btn sm" onClick={() => setRemote({ mode: 'manage' })}>🛰 원격 서버</button>
            <button className="btn sm ghost" onClick={() => setShowHelp(true)}>CLI·도움말</button>
            <span className={`live-dot ${live ? 'on' : ''}`} title={live ? '실시간 연결됨' : '실시간 연결 끊김, 재연결 중'}>● 실시간</span>
          </div>
        ) : <span className="chip">서버 연결 중...</span>}
      </header>
      <main className="layout">
        {/* 왼쪽: 업로드와 진행 중 목록 / 오른쪽: 보관함과 전송 기록. 넓은 화면에서는 전체가 한 화면에 들어간다 */}
        <div className="col-side">
          <DropZone onFiles={add} onBundle={addBundle} />
          <UploadList items={upload.items} onCancel={upload.cancel} onRetry={upload.retry} onClear={upload.clearFinished} />
          <RemoteJobs jobs={jobs} onChanged={refreshJobs} onFetch={() => setRemote({ mode: 'manage' })} />
        </div>
        <div className="col-main">
          <FileTable files={files} bundles={bundles} onChanged={refresh}
            onRemoteSend={(ref, label) => setRemote({ mode: 'send', ref, label })}
            onRemoteSendFiles={(fileIds, label) => setRemote({ mode: 'send', fileIds, label })} />
          <LogTable logs={logs} onRefresh={refresh} />
        </div>
      </main>
      {showNet && <NetInfoDialog onClose={() => setShowNet(false)} />}
      {showHelp && <HelpDialog base={base} onClose={() => setShowHelp(false)} />}
      {dragging && (
        <div className="dropover" aria-hidden>
          <div><b>놓으면 바로 올라갑니다</b><span>파일은 낱개로, 폴더는 한 항목으로 저장됩니다</span></div>
        </div>
      )}
      {notice && <div className="toast" role="status">{notice}</div>}
      {remote && (
        <RemoteDialog target={remote} onClose={() => setRemote(null)}
          onStarted={() => { refreshJobs(); window.setTimeout(refresh, 500) }} />
      )}
    </div>
  )
}
