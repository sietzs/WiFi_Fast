// 백엔드 API 호출 함수 모음. 모든 경로는 /api 로 시작한다.

export type ServerInfo = {
  ip: string
  client_ip: string // 서버가 본 내 IP
  same_subnet: boolean // 서버와 같은 망인지
  port: number
  chunk_size: number
  disk_free: number
  disk_total: number
  tz_offset_sec: number // 서버 시각의 UTC 대비 오프셋(초). 기록 시각을 내 시간대로 바꿀 때 사용
}

export type InitResult = {
  upload_id: string
  chunk_size: number
  total_chunks: number
  received: number[] // 이미 서버가 받은 청크 번호 (이어받기)
  resumed: boolean
  done?: boolean // 폴더 이어받기 시 이미 올라간 파일이면 true → 건너뜀
}

// 보관함의 폴더 한 건. 안에 든 파일 목록도 함께 온다.
export type StoredBundle = {
  id: number
  name: string
  file_count: number
  total_size: number
  created_at: string
  uploader_ip: string | null
  uploader_agent: string | null
  upload_ms: number | null
  downloads: number
  files: { id: number; name: string; rel_path: string; size: number }[]
}

export type StoredFile = {
  id: number
  name: string
  size: number
  created_at: string
  uploader_ip: string | null
  uploader_agent: string | null
  upload_ms: number | null
  downloads: number
}

// 원격(SSH) 서버 접속 정보. 비밀번호·키 본문은 서버가 절대 내려주지 않는다.
export type RemoteHost = {
  id: number
  name: string
  host: string
  port: number
  username: string
  auth_type: 'password' | 'key'
  key_path: string | null
  host_key: string | null
}
export type RemoteHostInput = {
  name: string
  host: string
  port: number
  username: string
  auth_type: 'password' | 'key'
  password?: string
  key_path?: string
  private_key?: string
  key_passphrase?: string
}
export type RemoteEntry = { name: string; is_dir: boolean; size: number; mtime: number }
export type RemoteListing = { path: string; parent: string | null; entries: RemoteEntry[] }
export type RemoteJob = {
  id: string
  direction: 'send' | 'fetch'
  host: string
  label: string
  state: 'queued' | 'running' | 'done' | 'error' | 'canceled'
  total_bytes: number
  done_bytes: number
  files_total: number
  files_done: number
  speed_bps: number
  eta_sec: number | null
  error: string
}

export type AccessLog = {
  id: number
  at: string
  action:
    | 'upload_start' | 'upload_resume' | 'upload_done' | 'upload_cancel' | 'download' | 'delete'
    | 'bundle_start' | 'bundle_done' | 'bundle_download' | 'bundle_delete'
    | 'remote_send' | 'remote_fetch' | 'remote_send_fail' | 'remote_fetch_fail'
  file_id: number | null
  file_name: string | null
  size: number | null
  bytes: number | null
  duration_ms: number | null
  client_ip: string
  same_subnet: boolean
  user_agent: string
  client_net: string
  detail: string | null
}

/**
 * 브라우저가 아는 회선 정보. Chrome 계열에서만 제공되며 추정치다.
 * 예: "wifi 4g 10Mbps rtt50". 서버 로그의 client_net 에 기록된다.
 */
export function clientNetHeader(): string {
  const nav = navigator as Navigator & {
    connection?: { type?: string; effectiveType?: string; downlink?: number; rtt?: number }
  }
  const c = nav.connection
  if (!c) return ''
  return [c.type, c.effectiveType, c.downlink != null ? `${c.downlink}Mbps` : '', c.rtt != null ? `rtt${c.rtt}` : '']
    .filter(Boolean).join(' ')
}

const NET_HEADERS = () => ({ 'X-Client-Net': clientNetHeader() })

/** 응답이 에러면 서버의 detail 메시지를 꺼내 throw */
async function check<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`
    try {
      const j = await res.json()
      if (j.detail) msg = j.detail
    } catch {
      /* JSON 아니면 상태 코드만 */
    }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  info: () => fetch('/api/info').then((r) => check<ServerInfo>(r)),

  // bundleId·relPath 를 주면 폴더 안의 파일로 올린다
  initUpload: (name: string, size: number, bundleId?: number, relPath?: string) =>
    fetch('/api/upload/init', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...NET_HEADERS() },
      body: JSON.stringify({ name, size, bundle_id: bundleId, rel_path: relPath }),
    }).then((r) => check<InitResult>(r)),

  initBundle: (name: string, fileCount: number, totalSize: number) =>
    fetch('/api/bundles/init', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...NET_HEADERS() },
      body: JSON.stringify({ name, file_count: fileCount, total_size: totalSize }),
    }).then((r) => check<{ bundle_id: number; resumed: boolean }>(r)),

  completeBundle: (id: number) =>
    fetch(`/api/bundles/${id}/complete`, { method: 'POST', headers: NET_HEADERS() }).then((r) =>
      check<{ id: number; name: string }>(r),
    ),

  listBundles: () => fetch('/api/bundles').then((r) => check<StoredBundle[]>(r)),

  deleteBundle: (id: number) =>
    fetch(`/api/bundles/${id}`, { method: 'DELETE' }).then((r) => check(r)),

  bundleDownloadUrl: (id: number) => `/api/bundles/${id}/download`,

  completeUpload: (uploadId: string) =>
    fetch(`/api/upload/${uploadId}/complete`, { method: 'POST' }).then((r) =>
      check<StoredFile>(r),
    ),

  cancelUpload: (uploadId: string) =>
    fetch(`/api/upload/${uploadId}`, { method: 'DELETE' }).then((r) => check(r)),

  listFiles: () => fetch('/api/files').then((r) => check<StoredFile[]>(r)),

  listLogs: (limit = 200) =>
    fetch(`/api/files/logs?limit=${limit}`).then((r) => check<AccessLog[]>(r)),

  // 배송 기록 삭제: ids 를 주면 선택 삭제, all 이면 전체 삭제
  deleteLogs: (opts: { ids?: number[]; all?: boolean }) =>
    fetch('/api/files/logs/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ids: opts.ids ?? [], all: !!opts.all }) }).then((r) => check<{ deleted: number }>(r)),

  deleteFile: (id: number) =>
    fetch(`/api/files/${id}`, { method: 'DELETE' }).then((r) => check(r)),

  downloadUrl: (id: number) => `/api/files/${id}/download`,

  // ── 원격(SSH) 전송 ──
  remoteHosts: () => fetch('/api/remote/hosts').then((r) => check<RemoteHost[]>(r)),
  addRemoteHost: (b: RemoteHostInput) =>
    fetch('/api/remote/hosts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) })
      .then((r) => check<{ id: number; host_key: string }>(r)),
  deleteRemoteHost: (id: number) =>
    fetch(`/api/remote/hosts/${id}`, { method: 'DELETE' }).then((r) => check(r)),
  remoteLs: (hostId: number, path: string) =>
    fetch(`/api/remote/hosts/${hostId}/ls?path=${encodeURIComponent(path)}`).then((r) => check<RemoteListing>(r)),
  // 보내기: ref(f12/b3) 하나, 또는 고른 파일 번호들(fileIds)
  remoteSend: (hostId: number, what: { ref?: string; fileIds?: number[] }, destDir: string) =>
    fetch('/api/remote/send', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ host_id: hostId, ref: what.ref, file_ids: what.fileIds, dest_dir: destDir }) })
      .then((r) => check<RemoteJob>(r)),
  remoteFetch: (hostId: number, remotePath: string) =>
    fetch('/api/remote/fetch', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ host_id: hostId, remote_path: remotePath }) }).then((r) => check<RemoteJob>(r)),
  remoteJobs: () => fetch('/api/remote/jobs').then((r) => check<RemoteJob[]>(r)),
  cancelRemoteJob: (id: string) =>
    fetch(`/api/remote/jobs/${id}/cancel`, { method: 'POST' }).then((r) => check(r)),
  clearRemoteJobs: () => fetch('/api/remote/jobs', { method: 'DELETE' }).then((r) => check(r)),
}

/**
 * 청크 하나를 PUT 한다. XMLHttpRequest 를 쓰는 이유:
 * fetch 는 업로드 진행률 이벤트가 없어서 16MB 단위로만 진행률이 움직이기 때문.
 */
export function putChunk(
  uploadId: string,
  index: number,
  blob: Blob,
  onProgress: (loadedBytes: number) => void,
  signal: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', `/api/upload/${uploadId}/chunk/${index}`)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = (e) => onProgress(e.loaded)
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`청크 ${index} 실패: HTTP ${xhr.status}`))
    xhr.onerror = () => reject(new Error(`청크 ${index} 네트워크 오류`))
    xhr.onabort = () => reject(new DOMException('aborted', 'AbortError'))
    signal.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.send(blob)
  })
}
