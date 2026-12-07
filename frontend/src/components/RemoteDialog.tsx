import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type RemoteHost, type RemoteHostInput, type RemoteListing } from '../api/client'
import { useFitCount } from '../hooks/useFitCount'
import { usePersistentState } from '../hooks/usePersistentState'
import { formatBytes } from '../utils/format'
import { useConfirm } from './ConfirmProvider'
import Pager, { PAGE_SIZE, pageCount } from './Pager'

// 열린 목적: 서버 관리·가져오기(manage) 또는 창고 항목을 원격으로 보내기(send)
export type RemoteMode =
  | { mode: 'manage' }
  | { mode: 'send'; ref?: string; fileIds?: number[]; label: string }

type Props = { target: RemoteMode; onClose: () => void; onStarted: () => void }

const EMPTY: RemoteHostInput = { name: '', host: '', port: 22, username: '', auth_type: 'password' }

/** 원격 서버 선택·등록 + 원격 폴더 탐색 + 보내기/가져오기 시작 */
export default function RemoteDialog({ target, onClose, onStarted }: Props) {
  const [hosts, setHosts] = useState<RemoteHost[]>([])
  // 마지막으로 보던 서버와 서버별 마지막 폴더, 최근 쓴 경로를 기억한다 (창을 닫아도 유지)
  const [lastHost, setLastHost] = usePersistentState<number | null>('wf.remote.host', null)
  const [lastPaths, setLastPaths] = usePersistentState<Record<string, string>>('wf.remote.paths', {})
  const [recents, setRecents] = usePersistentState<Record<string, string[]>>('wf.remote.recent', {})
  const [hostId, setHostId] = useState<number | null>(lastHost)
  const [pathInput, setPathInput] = useState('') // 직접 입력하는 절대 경로
  const [listRef, per] = useFitCount({ itemH: 38, max: PAGE_SIZE }) // 폴더 목록 한 페이지 줄 수
  const confirm = useConfirm()
  const seq = useRef(0) // 조회 요청 번호: 늦게 도착한 오래된 응답이 화면을 덮어쓰지 않게 한다
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState<RemoteHostInput>(EMPTY)
  const [keySource, setKeySource] = useState<'path' | 'text'>('path')
  const [listing, setListing] = useState<RemoteListing | null>(null)
  const [page, setPage] = useState(1)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const loadHosts = useCallback(async () => {
    const hs = await api.remoteHosts()
    setHosts(hs)
    // 마지막에 보던 서버가 아직 있으면 그대로, 없으면 첫 번째 서버
    setHostId((cur) => (cur && hs.some((h) => h.id === cur) ? cur : hs[0]?.id ?? null))
    if (hs.length === 0) setAdding(true)
  }, [])
  // Esc 로 닫기 (바깥 클릭으로는 닫히지 않는다)
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [onClose])
  useEffect(() => { loadHosts().catch((e) => setErr(String(e.message))) }, [loadHosts])

  // 서버를 고르면 로그인 홈 폴더부터 보여준다
  const browse = useCallback(async (id: number, path: string) => {
    const my = ++seq.current
    setBusy(true); setErr('')
    try {
      const l = await api.remoteLs(id, path)
      if (my !== seq.current) return // 그 사이 다른 조회가 시작됨 → 이 응답은 버린다
      setListing(l)
      setPathInput(l.path)
      setPage(1)
      // 성공한 경로를 기억: 다음에 창을 열면 여기서 시작한다
      setLastHost(id)
      setLastPaths((p) => ({ ...p, [id]: l.path }))
      setRecents((r) => ({ ...r, [id]: [l.path, ...(r[id] ?? []).filter((x) => x !== l.path)].slice(0, 8) }))
    } catch (e) {
      if (my !== seq.current) return
      setListing(null); setErr((e as Error).message)
    } finally {
      if (my === seq.current) setBusy(false)
    }
  }, [])
  // 서버를 고르면(또는 창을 열면) 마지막으로 보던 폴더부터. 그 경로가 사라졌으면 홈 폴더로 돌아간다.
  useEffect(() => {
    if (!hostId || adding) return
    const saved = lastPaths[String(hostId)] ?? ''
    const my = ++seq.current
    setBusy(true)
    setListing(null)
    api.remoteLs(hostId, saved).then((l) => {
      if (my !== seq.current) return
      setListing(l); setPathInput(l.path); setPage(1); setErr(''); setBusy(false)
    }).catch(() => { if (my === seq.current) browse(hostId, '') })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hostId, adding])

  const submit = async () => {
    setBusy(true); setErr('')
    try {
      const body: RemoteHostInput = { ...form, name: form.name || form.host }
      if (form.auth_type === 'key') {
        if (keySource === 'path') delete body.private_key
        else delete body.key_path
      }
      const r = await api.addRemoteHost(body)
      setForm(EMPTY); setAdding(false)
      await loadHosts()
      setHostId(r.id)
      setMsg('서버를 등록했습니다.')
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const removeHost = async (h: RemoteHost) => {
    if (!(await confirm({ title: '접속 정보 삭제', danger: true, confirmText: '삭제',
      message: <><b>{h.name}</b> ({h.username}@{h.host}) 접속 정보를 삭제할까요?<br />원격 서버의 파일은 그대로입니다.</> }))) return
    await api.deleteRemoteHost(h.id)
    setListing(null)
    await loadHosts()
  }

  const start = async (fn: () => Promise<unknown>, doneMsg: string) => {
    setBusy(true); setErr('')
    try {
      await fn()
      setMsg(doneMsg)
      onStarted()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const entries = listing?.entries ?? []
  const cur = Math.min(page, pageCount(entries.length, per))
  const shown = entries.slice((cur - 1) * per, cur * per)
  const join = (n: string) => (listing!.path === '/' ? '' : listing!.path) + '/' + n
  const host = hosts.find((h) => h.id === hostId)
  const sending = target.mode === 'send'
  const set = (k: keyof RemoteHostInput, v: string | number) => setForm((f) => ({ ...f, [k]: v }))

  return (
    <div className="modal-bg">
      <div className="modal card wide fitcard">
        <div className="card-head">
          <h2>🛰 {sending ? `원격으로 보내기 · ${target.label}` : '원격 서버 (SSH)'}</h2>
          <button className="btn sm" onClick={onClose}>닫기 ✕</button>
        </div>
        <div className="card-body dlg-body">
          <div className="rp">
          {/* 왼쪽: 등록된 서버 목록 (누르면 그 서버의 폴더를 연다) */}
          <aside className="hosts" aria-label="등록된 서버">
            {hosts.map((h) => (
              <button key={h.id} className={`host${h.id === hostId && !adding ? ' on' : ''}`}
                onClick={() => { setAdding(false); setErr(''); setMsg(''); setHostId(h.id); setLastHost(h.id) }}>
                <b>{h.name}</b>
                <small>{h.username}@{h.host}:{h.port}</small>
                <small>{h.auth_type === 'password' ? '비밀번호' : 'SSH 키'}</small>
              </button>
            ))}
            {!hosts.length && <p className="muted-note">등록된 서버가 없습니다.</p>}
            <button className={`btn sm${adding ? ' primary' : ''}`} onClick={() => { setAdding(true); setErr(''); setMsg('') }}>+ 서버 등록</button>
          </aside>

          <div className="rp-main">
          {host && !adding && (
            <div className="rp-title">
              <h3>{host.name} <small>{host.username}@{host.host}:{host.port}</small></h3>
              <button className="btn sm danger" onClick={() => removeHost(host)}>접속 정보 삭제</button>
            </div>
          )}

          {adding ? (
            <div className="remote-form">
              <label>별칭<input value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="예: 학습 서버" /></label>
              <label>주소(IP/도메인)<input value={form.host} onChange={(e) => set('host', e.target.value)} placeholder="localhost" /></label>
              <label>포트<input type="number" value={form.port} onChange={(e) => set('port', Number(e.target.value))} /></label>
              <label>계정<input value={form.username} onChange={(e) => set('username', e.target.value)} autoComplete="off" /></label>
              <label>인증 방식
                <select value={form.auth_type} onChange={(e) => set('auth_type', e.target.value)}>
                  <option value="password">비밀번호</option>
                  <option value="key">SSH 개인키</option>
                </select>
              </label>
              {form.auth_type === 'password' ? (
                <label>비밀번호<input type="password" value={form.password ?? ''} onChange={(e) => set('password', e.target.value)} autoComplete="new-password" /></label>
              ) : (
                <>
                  <label>키 입력 방법
                    <select value={keySource} onChange={(e) => setKeySource(e.target.value as 'path' | 'text')}>
                      <option value="path">이 서버(229)에 있는 키 파일 경로</option>
                      <option value="text">개인키 본문 붙여넣기</option>
                    </select>
                  </label>
                  {keySource === 'path' ? (
                    <label>키 파일 경로<input value={form.key_path ?? ''} onChange={(e) => set('key_path', e.target.value)} placeholder="~/.ssh/id_ed25519" /></label>
                  ) : (
                    <label className="wide-field">개인키 본문<textarea rows={4} value={form.private_key ?? ''} onChange={(e) => set('private_key', e.target.value)} placeholder="-----BEGIN OPENSSH PRIVATE KEY-----" /></label>
                  )}
                  <label>키 암호(있을 때)<input type="password" value={form.key_passphrase ?? ''} onChange={(e) => set('key_passphrase', e.target.value)} autoComplete="new-password" /></label>
                </>
              )}
              <p className="hint">
                ⚠ 비밀번호·키는 암호화해 서버에 저장하고 화면에 다시 보여주지 않습니다. 다만 이 화면은 http 라서
                입력하는 순간에는 사내망에 암호화 없이 전달됩니다. 가능하면 <b>키 파일 경로</b> 방식을 쓰세요.
                처음 접속할 때 서버 지문을 기록하고, 이후 달라지면 접속을 막습니다.
              </p>
              <div className="form-actions">
                {hosts.length > 0 && <button className="btn" disabled={busy} onClick={() => { setAdding(false); setErr('') }}>취소</button>}
                <button className="btn primary" disabled={busy || !form.host || !form.username} onClick={submit}>
                  {busy ? '접속 확인 중...' : '접속 확인 후 등록'}
                </button>
              </div>
            </div>
          ) : listing ? (
            <>
              {/* 현재 원격 경로 */}
              <div className="remote-path">
                <button className="btn sm" disabled={!listing.parent || busy} onClick={() => browse(hostId!, listing.parent!)}>⬆ 상위</button>
                <input className="path-input" value={pathInput} spellCheck={false}
                  placeholder="/절대/경로 를 입력하고 Enter"
                  onChange={(e) => setPathInput(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && pathInput.trim()) browse(hostId!, pathInput.trim()) }} />
                <button className="btn sm" disabled={busy || !pathInput.trim()} onClick={() => browse(hostId!, pathInput.trim())}>이동</button>
                <button className="btn sm" disabled={busy} onClick={() => browse(hostId!, listing.path)}>새로고침</button>
                {sending && (
                  <button className="btn sm primary" disabled={busy}
                    onClick={() => start(() => api.remoteSend(hostId!, { ref: (target as { ref?: string }).ref, fileIds: (target as { fileIds?: number[] }).fileIds }, listing.path),
                      `'${listing.path}' 로 보내기를 시작했습니다. 진행 상황은 원격 전송 현황에서 확인하세요.`)}>
                    📤 이 폴더로 보내기
                  </button>
                )}
              </div>
              {(recents[String(hostId)] ?? []).length > 1 && (
                <div className="recent">
                  <span>최근</span>
                  {(recents[String(hostId)] ?? []).map((p) => (
                    <button key={p} className={`chip-btn${p === listing.path ? ' on' : ''}`} title={p}
                      onClick={() => browse(hostId!, p)}>{p.length > 34 ? '…' + p.slice(-33) : p}</button>
                  ))}
                </div>
              )}
              <div className="fit remote-fit" ref={listRef}>
              <ul className="members remote-list">
                {entries.length === 0 && <li className="empty">비어 있는 폴더입니다</li>}
                {shown.map((e) => (
                  <li key={e.name}>
                    {e.is_dir ? (
                      <button className="link-btn mname" onClick={() => browse(hostId!, join(e.name))}>📁 {e.name}</button>
                    ) : (
                      <span className="mname" title={e.name}>📄 {e.name}</span>
                    )}
                    <span className="msize">{e.is_dir ? '' : formatBytes(e.size)}</span>
                    {!sending && (
                      <button className="btn sm primary" disabled={busy}
                        onClick={() => start(() => api.remoteFetch(hostId!, join(e.name)),
                          `'${e.name}' 가져오기를 시작했습니다. 진행 상황은 원격 전송 현황에서 확인하세요.`)}>
                        📥 가져오기
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              </div>
              <Pager page={cur} total={entries.length} size={per} onChange={setPage} />
            </>
          ) : (
            !err && <div className="empty">{busy ? '원격 서버에 접속 중...' : '서버를 선택하세요'}</div>
          )}
          {err && <div className="error-msg">⚠ {err}</div>}
          {msg && <div className="ok-msg">✔ {msg}</div>}
          </div>
          </div>
        </div>
      </div>
    </div>
  )
}
