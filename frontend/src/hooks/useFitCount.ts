import { useLayoutEffect, useState } from 'react'

type Opts = {
  itemH: number // 항목 하나의 (고정) 높이 px
  gap?: number // 항목 사이 간격 px
  minColW?: number // 카드 그리드면 카드 최소 너비 px (열 수 계산용). 없으면 1열
  max: number // 한 페이지 최대 개수
}

/** 컨테이너 크기를 재서 '스크롤 없이 들어가는 항목 수'를 구한다.
 *  넓은 화면(>=1100px)에서는 화면 높이에 맞춰 개수를 줄이고, 좁은 화면은 max 개를 쓰고 페이지가 스크롤된다.
 *  반환: [컨테이너에 붙일 ref, 한 페이지에 보여줄 개수, 컨테이너 요소, 들어가는 줄 수(좁은 화면이면 null)] */
export function useFitCount({ itemH, gap = 0, minColW, max }: Opts) {
  // 콜백 ref: 컨테이너가 나중에 생겨도(예: 비어 있다가 항목이 생길 때) 그때 측정을 시작한다
  const [el, ref] = useState<HTMLDivElement | null>(null)
  const [n, setN] = useState(max)
  const [rows, setRows] = useState<number | null>(null) // 들어가는 줄 수 (넓은 화면에서만). 남는 높이를 줄마다 나눠 채울 때 쓴다

  useLayoutEffect(() => {
    if (!el) return
    const mq = window.matchMedia('(min-width: 1100px)')
    const calc = () => {
      if (!mq.matches) {
        setN(max)
        setRows(null)
        return
      }
      // 안쪽 여백(padding)을 뺀 실제 내용 영역 크기로 계산한다
      const cs = getComputedStyle(el)
      const w = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
      const h = el.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom)
      const cols = minColW ? Math.max(1, Math.floor((w + gap) / (minColW + gap))) : 1
      const rows = Math.max(1, Math.floor((h + gap) / (itemH + gap)))
      const fit = Math.min(max, Math.max(1, rows * cols))
      setN(fit)
      setRows(Math.ceil(fit / cols))
    }
    const ro = new ResizeObserver(calc)
    ro.observe(el)
    mq.addEventListener('change', calc)
    calc()
    return () => {
      ro.disconnect()
      mq.removeEventListener('change', calc)
    }
  }, [el, itemH, gap, minColW, max])

  return [ref, n, el, rows] as const
}
