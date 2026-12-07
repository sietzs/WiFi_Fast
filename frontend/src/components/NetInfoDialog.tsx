import { useEffect, useState } from 'react'
import { formatBytes, shortAgent } from '../utils/format'

type Props = { onClose: () => void }

type NetCheck = {
  client_ip: string
  client_mac: string | null
  same_subnet: boolean
  server_ip: string
  subnet: string | null
  server_nic: { name: string | null; wireless: boolean | null; speed_mbps: number | null }
  user_agent: string
  client_net: string
}

type Speed = {
  rttMin: number; rttAvg: number; rttMax: number
  down1: number // 연결 1개로 받은 속도 (바이트/초)
  downN: number // 연결 4개로 동시에 받은 속도
  up: number // 올린 속도
}

// 브라우저가 제공하는 회선 정보 (Chrome 계열만, 데스크톱에서는 type 이 없는 경우가 많다)
type Conn = { type?: string; effectiveType?: string; downlink?: number; rtt?: number; saveData?: boolean }
const browserConn = (): Conn | null => {
  const c = (navigator as unknown as { connection?: Conn }).connection
  return c ? { type: c.type, effectiveType: c.effectiveType, downlink: c.downlink, rtt: c.rtt, saveData: c.saveData } : null
}

const mbps = (bytesPerSec: number) => (bytesPerSec * 8) / 1e6
const fmtSpeed = (b: number) => `${(b / 1048576).toFixed(1)} MB/s (${mbps(b).toFixed(0)} Mbps)`

/** 내 연결 정보 창: 서버가 본 접속 정보 + 브라우저가 알려주는 회선 정보 + 속도 측정 */
export default function NetInfoDialog({ onClose }: Props) {
  const [info, setInfo] = useState<NetCheck | null>(null)
  const [err, setErr] = useState('')
  const [phase, setPhase] = useState('') // 측정 진행 문구
  const [speed, setSpeed] = useState<Speed | null>(null)
  const conn = browserConn()

  useEffect(() => {
    fetch('/api/netcheck/info').then((r) => r.json()).then(setInfo).catch((e) => setErr(String(e)))
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [onClose])

  // 서버에서 mb MB 를 받아 걸린 시간으로 속도를 구한다
  const downloadOnce = async (mb: number) => {
    const t0 = performance.now()
    const r = await fetch(`/api/netcheck/download?mb=${mb}&t=${Math.random()}`, { cache: 'no-store' })
    const reader = r.body!.getReader()
    let n = 0
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      n += value.length
    }
    return n
      ? { bytes: n, sec: (performance.now() - t0) / 1000 }
      : { bytes: 0, sec: 1 }
  }

  const runTest = async () => {
    setErr(''); setSpeed(null)
    try {
      setPhase('응답 시간 측정 중...')
      const rtts: number[] = []
      for (let i = 0; i < 10; i++) {
        const t0 = performance.now()
        await fetch(`/api/netcheck/ping?t=${Math.random()}`, { cache: 'no-store' })
        rtts.push(performance.now() - t0)
      }
      setPhase('다운로드 속도 측정 중 (연결 1개)...')
      const d1 = await downloadOnce(64)
      setPhase('다운로드 속도 측정 중 (연결 4개)...')
      const t0 = performance.now()
      const parts = await Promise.all([0, 1, 2, 3].map(() => downloadOnce(32)))
      const nBytes = parts.reduce((a, p) => a + p.bytes, 0)
      const dN = nBytes / ((performance.now() - t0) / 1000)
      setPhase('업로드 속도 측정 중...')
      const body = new Blob([new Uint8Array(32 * 1024 * 1024)])
      const u0 = performance.now()
      await fetch('/api/netcheck/upload', { method: 'POST', body, cache: 'no-store' })
      const up = body.size / ((performance.now() - u0) / 1000)
      setSpeed({
        rttMin: Math.min(...rtts), rttMax: Math.max(...rtts), rttAvg: rtts.reduce((a, b) => a + b, 0) / rtts.length,
        down1: d1.bytes / d1.sec, downN: dN, up,
      })
    } catch (e) {
      setErr(`측정 실패: ${(e as Error).message}`)
    } finally {
      setPhase('')
    }
  }

  const nic = info?.server_nic
  const nicLimit = nic?.speed_mbps ? (nic.speed_mbps / 8) * 1e6 : null // 서버 랜카드 이론 최대 (바이트/초)

  return (
    <div className="modal-bg">
      <div className="modal card wide">
        <div className="card-head">
          <h2>📡 내 연결 정보</h2>
          <button className="btn sm" onClick={onClose}>닫기 ✕</button>
        </div>
        <div className="card-body netinfo">
          <h3>서버가 본 내 접속</h3>
          {info ? (
            <dl className="kv">
              <div><dt>내 IP</dt><dd>{info.client_ip}</dd></div>
              <div><dt>같은 망</dt><dd>{info.same_subnet ? '예 · 서버와 같은 대역이라 외부 인터넷을 거치지 않음' : '아니오 · 다른 망에서 접속 중'}</dd></div>
              <div><dt>서버 IP / 대역</dt><dd>{info.server_ip}{info.subnet ? ` · ${info.subnet}` : ''}</dd></div>
              <div><dt>내 MAC 주소</dt><dd>{info.client_mac ?? '확인 불가 (같은 망일 때만 보임)'}</dd></div>
              <div><dt>브라우저 / OS</dt><dd>{shortAgent(info.user_agent)}</dd></div>
              <div>
                <dt>서버 랜카드</dt>
                <dd>
                  {nic?.name ?? '-'} · {nic?.wireless === null ? '-' : nic?.wireless ? '무선' : '유선'}
                  {nic?.speed_mbps ? ` · ${nic.speed_mbps} Mbps (최대 약 ${Math.round((nic.speed_mbps * 1e6) / 8 / 1048576)} MB/s)` : ''}
                </dd>
              </div>
            </dl>
          ) : (
            <div className="empty">불러오는 중...</div>
          )}

          <h3>브라우저가 알려주는 회선 정보 <span className="sub">대략적인 추정값 (실측은 아래 속도 측정)</span></h3>
          {conn && (conn.effectiveType || conn.type) ? (
            <dl className="kv">
              {conn.type && <div><dt>연결 종류</dt><dd>{conn.type}</dd></div>}
              {conn.effectiveType && <div><dt>체감 품질</dt><dd>{conn.effectiveType}</dd></div>}
              {conn.downlink != null && <div><dt>예상 속도</dt><dd>{conn.downlink} Mbps</dd></div>}
              {conn.rtt != null && <div><dt>예상 지연</dt><dd>{conn.rtt} ms</dd></div>}
            </dl>
          ) : (
            <p className="hint">이 브라우저는 연결 종류를 알려주지 않습니다. (Wi-Fi 이름·신호 세기는 보안상 웹페이지가 읽을 수 없습니다)</p>
          )}

          <h3>속도 측정 <span className="sub">서버까지 실제 전송 속도</span></h3>
          <div className="speed-row">
            <button className="btn primary" disabled={!!phase} onClick={runTest}>{phase ? '측정 중...' : '속도 측정 시작'}</button>
            {phase && <span className="phase">{phase}</span>}
          </div>
          {speed && (
            <dl className="kv">
              <div><dt>응답 시간</dt><dd>평균 {speed.rttAvg.toFixed(1)} ms · 최소 {speed.rttMin.toFixed(1)} · 최대 {speed.rttMax.toFixed(1)}</dd></div>
              <div><dt>다운로드 (연결 1개)</dt><dd><b>{fmtSpeed(speed.down1)}</b></dd></div>
              <div><dt>다운로드 (연결 4개)</dt><dd><b>{fmtSpeed(speed.downN)}</b></dd></div>
              <div><dt>업로드</dt><dd><b>{fmtSpeed(speed.up)}</b></dd></div>
              {nicLimit && (
                <div><dt>서버 한계 대비</dt><dd>다운로드 {Math.round((speed.down1 / nicLimit) * 100)}% 수준 (서버 랜카드 최대 {formatBytes(nicLimit)}/s)</dd></div>
              )}
            </dl>
          )}

          <h3>Wi-Fi 이름·신호는 내 PC에서 직접</h3>
          <p className="hint">
            웹페이지는 보안상 SSID·신호 세기를 읽을 수 없습니다. PC 명령창에서 확인하세요.<br />
            Windows: <code>netsh wlan show interfaces</code> (SSID, 신호, 수신/전송 속도 표시)<br />
            macOS: <code>/System/Library/PrivateFrameworks/Apple80211.framework/Resources/airport -I</code><br />
            Linux: <code>nmcli dev wifi</code> 또는 <code>iw dev wlan0 link</code>
          </p>
          {err && <div className="error-msg">⚠ {err}</div>}
        </div>
      </div>
    </div>
  )
}
