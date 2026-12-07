import { useCallback, useState } from 'react'

/** localStorage 에 값을 저장해 두는 useState. 모달을 닫았다 다시 열거나 새로고침해도 유지된다.
 *  저장소를 못 쓰는 환경(사생활 보호 모드 등)에서는 조용히 일반 state 처럼만 동작한다. */
export function usePersistentState<T>(key: string, initial: T): [T, (v: T | ((p: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(key)
      return raw === null ? initial : (JSON.parse(raw) as T)
    } catch {
      return initial
    }
  })
  const set = useCallback((v: T | ((p: T) => T)) => {
    setValue((prev) => {
      const next = typeof v === 'function' ? (v as (p: T) => T)(prev) : v
      try { localStorage.setItem(key, JSON.stringify(next)) } catch { /* 저장 불가 → 무시 */ }
      return next
    })
  }, [key])
  return [value, set]
}
