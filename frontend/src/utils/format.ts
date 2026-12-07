// 바이트·속도·시간 표시용 유틸

/** 바이트 수를 사람이 읽기 쉬운 단위로 (예: 1.5 GB) */
export function formatBytes(n: number): string {
  if (n < 1024) return `${Math.round(n)} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let v = n / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`
}

/** 초당 바이트를 속도 문자열로 (예: 85.3 MB/s) */
export function formatSpeed(bps: number): string {
  return `${formatBytes(bps)}/s`
}

/** 남은 초를 "n분 n초" 형태로 */
export function formatEta(sec: number): string {
  if (!isFinite(sec) || sec < 0) return '계산 중'
  if (sec < 60) return `${Math.ceil(sec)}초`
  const m = Math.floor(sec / 60)
  const s = Math.ceil(sec % 60)
  if (m < 60) return `${m}분 ${s}초`
  return `${Math.floor(m / 60)}시간 ${m % 60}분`
}

/** User-Agent 문자열에서 브라우저·OS 를 짧게 뽑는다 (예: "Chrome / Windows") */
export function shortAgent(ua: string | null | undefined): string {
  if (!ua) return '-'
  const browser = /Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : 'Browser'
  const os = /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'macOS' : /Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS' : /Linux/.test(ua) ? 'Linux' : ''
  return os ? `${browser} / ${os}` : browser
}

/** 바이트와 밀리초로 평균 속도 문자열 */
export function avgSpeed(bytes: number | null, ms: number | null): string {
  if (!bytes || !ms) return '-'
  return formatSpeed(bytes / (ms / 1000))
}

// ── 시각 표시 ──
// 서버는 기록 시각을 서버 시간대(현재 UTC)의 문자열("2026-10-13 02:39:05")로 내려준다.
// 서버의 UTC 오프셋을 받아 실제 시각으로 되돌린 뒤, 보는 사람(브라우저)의 시간대로 표시한다.
let serverOffsetSec = 0

export function setServerOffset(sec: number): void {
  serverOffsetSec = sec
}

/** 서버 시각 문자열 → 내 시간대의 "MM-DD HH:mm" */
export function localTime(s: string | null | undefined, withSeconds = false): string {
  if (!s) return '-'
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(s)
  if (!m) return s
  const [y, mo, d, h, mi, se] = m.slice(1).map(Number)
  const ms = Date.UTC(y, mo - 1, d, h, mi, se) - serverOffsetSec * 1000 // 서버 시각 → 진짜 UTC 시각
  const t = new Date(ms)
  const p = (n: number) => String(n).padStart(2, '0')
  const base = `${p(t.getMonth() + 1)}-${p(t.getDate())} ${p(t.getHours())}:${p(t.getMinutes())}`
  return withSeconds ? `${base}:${p(t.getSeconds())}` : base
}
