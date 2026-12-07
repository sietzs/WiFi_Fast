// 페이지 이동 버튼. 번호는 한 번에 최대 10개만 보여주고, «/» 로 10개 폴더 단위 이동한다.
type Props = {
  page: number // 현재 페이지 (1부터)
  total: number // 전체 항목 수
  size: number // 한 페이지 항목 수
  onChange: (page: number) => void
}

export const PAGE_SIZE = 10 // 한 페이지에 보여줄 항목 수
const GROUP_SIZE = 10 // 한 번에 보여줄 페이지 번호 수

/** 전체 페이지 수 (항목이 0개여도 최소 1) */
export const pageCount = (total: number, size = PAGE_SIZE) => Math.max(1, Math.ceil(total / size))

export default function Pager({ page, total, size, onChange }: Props) {
  const last = pageCount(total, size)
  if (last <= 1) return null // 한 페이지면 이동 버튼이 필요 없음

  // 현재 페이지가 속한 번호 폴더 (1~10, 11~20, ...)
  const group = Math.floor((page - 1) / GROUP_SIZE)
  const start = group * GROUP_SIZE + 1
  const end = Math.min(last, start + GROUP_SIZE - 1)
  const pages = Array.from({ length: end - start + 1 }, (_, i) => start + i)

  return (
    <div className="pager">
      <button className="btn sm" disabled={start <= 1} onClick={() => onChange(start - 1)} title="이전 10페이지">«</button>
      <button className="btn sm" disabled={page <= 1} onClick={() => onChange(page - 1)}>‹ 이전</button>
      {pages.map((p) => (
        <button key={p} className={`btn sm num${p === page ? ' primary' : ''}`} onClick={() => onChange(p)}>{p}</button>
      ))}
      <button className="btn sm" disabled={page >= last} onClick={() => onChange(page + 1)}>다음 ›</button>
      <button className="btn sm" disabled={end >= last} onClick={() => onChange(end + 1)} title="다음 10페이지">»</button>
    </div>
  )
}
