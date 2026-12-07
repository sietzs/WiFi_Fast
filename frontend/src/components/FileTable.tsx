import { useRef, useState } from 'react'
import { api, type StoredBundle, type StoredFile } from '../api/client'
import { avgSpeed, formatBytes, localTime } from '../utils/format'
import { useFitCount } from '../hooks/useFitCount'
import { useConfirm } from './ConfirmProvider'
import Pager, { pageCount } from './Pager'

type Props = {
  files: StoredFile[]
  bundles: StoredBundle[]
  onChanged: () => void
  onRemoteSend: (ref: string, label: string) => void // 원격 서버로 보내기
  onRemoteSendFiles: (fileIds: number[], label: string) => void // 고른 파일 여러 개를 원격으로
}

// 창고 한 칸: 낱개 파일 또는 폴더
type Row =
  | { kind: 'file'; key: string; at: string; f: StoredFile }
  | { kind: 'bundle'; key: string; at: string; b: StoredBundle }

const MEMBER_PAGE = 12 // 폴더 내용 보기에서 한 페이지에 보여줄 파일 수

const nameOf = (r: Row) => (r.kind === 'file' ? r.f.name : r.b.name)
const sizeOf = (r: Row) => (r.kind === 'file' ? r.f.size : r.b.total_size)

/** 월-일 시:분 까지만 짧게 */
const shortTime = (t: string) => localTime(t)

/** 보관함: 파일·폴더를 카드로 보여준다. 표처럼 가로로 잘리거나 스크롤되지 않는다. */
export default function FileTable({ files, bundles, onChanged, onRemoteSend, onRemoteSendFiles }: Props) {
  const [q, setQ] = useState('')
  const [sort, setSort] = useState<'new' | 'name' | 'size'>('new') // 정렬: 최신순 / 이름순 / 큰 것부터
  const [mq, setMq] = useState('') // 폴더 내용 안에서 찾기
  const confirm = useConfirm()
  const [page, setPage] = useState(1) // 현재 페이지 (10개씩)
  const [peek, setPeek] = useState<StoredBundle | null>(null) // 내용을 열어 본 폴더
  const [peekPage, setPeekPage] = useState(1)
  const [picked, setPicked] = useState<Set<number>>(new Set()) // 내용에서 고른 파일 번호 (페이지를 넘겨도 유지)
  const lastPick = useRef<number | null>(null) // Shift 범위 선택용
  // 화면 높이에 맞춰 한 페이지 카드 수를 정한다 (스크롤이 생기지 않게)
  const [bodyRef, per, , fitRows] = useFitCount({ itemH: 118, gap: 12, minColW: 300, max: 24 })
  const [memRef, memPer] = useFitCount({ itemH: 36, max: MEMBER_PAGE })

  const rows: Row[] = [
    ...files.map((f): Row => ({ kind: 'file', key: `f${f.id}`, at: f.created_at, f })),
    ...bundles.map((b): Row => ({ kind: 'bundle', key: `b${b.id}`, at: b.created_at, b })),
  ]
    .filter((r) => nameOf(r).toLowerCase().includes(q.toLowerCase()))
    .sort(sort === 'name' ? (a, b) => nameOf(a).localeCompare(nameOf(b))
      : sort === 'size' ? (a, b) => sizeOf(b) - sizeOf(a)
      : (a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0))

  // 삭제 등으로 페이지 수가 줄면 마지막 페이지로 맞춤
  const curPage = Math.min(page, pageCount(rows.length, per))
  const pageRows = rows.slice((curPage - 1) * per, curPage * per)

  const removeFile = async (f: StoredFile) => {
    if (!(await confirm({ title: '파일 삭제', danger: true, confirmText: '삭제',
      message: <><b>{f.name}</b> 파일을 삭제할까요?<br />삭제하면 되돌릴 수 없습니다.</> }))) return
    await api.deleteFile(f.id)
    onChanged()
  }
  const removeBundle = async (b: StoredBundle) => {
    if (!(await confirm({ title: '폴더 삭제', danger: true, confirmText: '폴더 삭제',
      message: <><b>{b.name}</b> 폴더(파일 {b.file_count}개)를 통째로 삭제할까요?<br />삭제하면 되돌릴 수 없습니다.</> }))) return
    await api.deleteBundle(b.id)
    if (peek?.id === b.id) setPeek(null)
    onChanged()
  }

  // 열려 있는 폴더 내용 (목록이 갱신되면 최신 값으로)
  const peekBundle = peek ? bundles.find((b) => b.id === peek.id) ?? null : null
  const memberPage = peekBundle ? Math.min(peekPage, pageCount(peekBundle.files.length, memPer)) : 1

  return (
    <section className="card fitcard">
      <div className="card-head">
        <h2>🗄 보관함 <span className="count">{files.length + bundles.length}건</span></h2>
        <div className="toolbar">
          <input className="search" type="search" aria-label="이름 검색" placeholder="🔍 이름 검색" value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
          <select className="select" aria-label="정렬" value={sort} onChange={(e) => { setSort(e.target.value as typeof sort); setPage(1) }}>
            <option value="new">최신순</option>
            <option value="name">이름순</option>
            <option value="size">큰 것부터</option>
          </select>
          <button className="btn sm" onClick={onChanged}>새로고침</button>
        </div>
      </div>

      <div className="card-body fit" ref={bodyRef}>
        {rows.length === 0 ? (
          <div className="empty">📭 보관 중인 파일이 없습니다</div>
        ) : (
          // 넓은 화면: 들어가는 줄 수만큼 칸을 나눠 카드가 남는 높이를 채운다 (아래가 비지 않게)
          <div className={`parcels${fitRows ? ' fill' : ''}`} style={fitRows ? { gridTemplateRows: `repeat(${fitRows}, minmax(0, 1fr))` } : undefined}>
            {pageRows.map((r) => {
              const isB = r.kind === 'bundle'
              const name = isB ? r.b.name : r.f.name
              const size = isB ? r.b.total_size : r.f.size
              const at = isB ? r.b.created_at : r.f.created_at
              const ip = isB ? r.b.uploader_ip : r.f.uploader_ip
              const agent = isB ? r.b.uploader_agent : r.f.uploader_agent
              const ms = isB ? r.b.upload_ms : r.f.upload_ms
              const dl = isB ? r.b.downloads : r.f.downloads
              return (
                <article className={`parcel ${isB ? 'bundle' : ''}`} key={r.key}>
                  <header>
                    <span className="box">{isB ? '📦' : '📄'}</span>
                    <span className="pname" title={name}>{name}</span>
                    <span className="status-pill done">{formatBytes(size)}</span>
                  </header>
                  <div className="meta" title={agent ?? ''}>
                    {isB && <b>파일 {r.b.file_count}개</b>}
                    <span>🕒{shortTime(at)}</span>
                    <span>💻{ip ?? "-"}</span>
                    <span title="업로드 속도">⬆{avgSpeed(size, ms)}</span>
                    <span title="다운로드 횟수">⬇{dl}회</span>
                  </div>
                  {/* 버튼은 같은 폭으로 한 줄에 맞춰 배치 */}
                  <div className={`acts ${isB ? 'four' : 'three'}`}>
                    {isB ? (
                      <>
                        <a className="btn sm primary" href={api.bundleDownloadUrl(r.b.id)} download={`${r.b.name}.zip`}>zip 받기</a>
                        <button className="btn sm" onClick={() => { setPeek(r.b); setPeekPage(1); setPicked(new Set()); lastPick.current = null }}>내용</button>
                        <button className="btn sm" title="SSH 로 다른 서버에 보내기" onClick={() => onRemoteSend(`b${r.b.id}`, r.b.name)}>원격 전송</button>
                        <button className="btn sm danger" onClick={() => removeBundle(r.b)}>삭제</button>
                      </>
                    ) : (
                      <>
                        <a className="btn sm primary" href={api.downloadUrl(r.f.id)} download={r.f.name}>받기</a>
                        <button className="btn sm" title="SSH 로 다른 서버에 보내기" onClick={() => onRemoteSend(`f${r.f.id}`, r.f.name)}>원격 전송</button>
                        <button className="btn sm danger" onClick={() => removeFile(r.f)}>삭제</button>
                      </>
                    )}
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </div>
      <Pager page={curPage} total={rows.length} size={per} onChange={setPage} />

      {/* 폴더 내용 보기: 파일이 많아도 스크롤 대신 페이지로 나눠 보여주고, 체크해서 원하는 파일만 전송할 수 있다 */}
      {peekBundle && (() => {
        const all = peekBundle.files
        const members = mq ? all.filter((f) => f.rel_path.toLowerCase().includes(mq.toLowerCase())) : all
        const pageMembers = members.slice((memberPage - 1) * memPer, memberPage * memPer)
        const chosen = all.filter((f) => picked.has(f.id)) // 검색으로 가려져도 고른 파일은 유지
        const chosenSize = chosen.reduce((a, f) => a + f.size, 0)
        const allOnPage = pageMembers.length > 0 && pageMembers.every((f) => picked.has(f.id))
        const setMany = (ids: number[], on: boolean) =>
          setPicked((prev) => {
            const n = new Set(prev)
            ids.forEach((id) => (on ? n.add(id) : n.delete(id)))
            return n
          })
        const clickRow = (idx: number, shift: boolean) => {
          const from = shift && lastPick.current != null ? lastPick.current : idx
          const [lo, hi] = [Math.min(from, idx), Math.max(from, idx)]
          const ids = pageMembers.slice(lo, hi + 1).map((f) => f.id)
          setMany(ids, !picked.has(pageMembers[idx].id))
          lastPick.current = idx
        }
        const close = () => { setPeek(null); setPicked(new Set()); setMq(''); lastPick.current = null }
        return (
          <div className="modal-bg">
            <div className="modal card fitcard">
              <div className="card-head">
                <h2>📁 {peekBundle.name} <span className="count">파일 {peekBundle.file_count}개</span></h2>
                <div className="toolbar">
                  <input className="search" type="search" aria-label="폴더 안에서 찾기" placeholder="폴더 안에서 찾기" value={mq}
                    onChange={(e) => { setMq(e.target.value); setPeekPage(1) }} />
                  <label className="check-all" title="이 페이지의 파일을 모두 선택/해제">
                    <input type="checkbox" checked={allOnPage} onChange={() => setMany(pageMembers.map((f) => f.id), !allOnPage)} /> 페이지 선택
                  </label>
                  <button className="btn sm" onClick={() => setMany(all.map((f) => f.id), chosen.length !== all.length)}>
                    {chosen.length === all.length ? '전체 해제' : `전체 선택 (${all.length})`}
                  </button>
                  <button className="btn sm primary" disabled={!chosen.length}
                    onClick={() => onRemoteSendFiles(chosen.map((f) => f.id), `${peekBundle.name} 선택 ${chosen.length}개`)}>
                    원격 전송{chosen.length ? ` (${chosen.length}개 · ${formatBytes(chosenSize)})` : ''}
                  </button>
                  <button className="btn sm" onClick={close}>닫기 ✕</button>
                </div>
              </div>
              <div className="card-body fit" ref={memRef}>
                <ul className="members">
                  {pageMembers.length === 0 && <li className="empty">'{mq}'와 일치하는 파일이 없습니다</li>}
                  {pageMembers.map((f, idx) => (
                    <li key={f.id} className={picked.has(f.id) ? 'picked' : ''} onClick={(e) => clickRow(idx, e.shiftKey)}>
                      <input type="checkbox" checked={picked.has(f.id)} readOnly />
                      <span className="mname" title={f.rel_path}>└ {f.rel_path}</span>
                      <span className="msize">{formatBytes(f.size)}</span>
                      <a className="btn sm" href={api.downloadUrl(f.id)} download={f.name} onClick={(e) => e.stopPropagation()}>받기</a>
                    </li>
                  ))}
                </ul>
              </div>
              <Pager page={memberPage} total={members.length} size={memPer} onChange={setPeekPage} />
            </div>
          </div>
        )
      })()}
    </section>
  )
}
