import { useEffect } from 'react'

/** CLI·도움말: 다른 리눅스 서버에서 명령으로 올리고 받는 방법 (README 의 요약) */
export default function HelpDialog({ base, onClose }: { base: string; onClose: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [onClose])

  return (
    <div className="modal-bg">
      <div className="modal card wide" role="dialog" aria-modal="true" aria-label="CLI·도움말">
        <div className="card-head">
          <h2>CLI·도움말</h2>
          <button className="btn sm" onClick={onClose} autoFocus>닫기 ✕</button>
        </div>
        <div className="card-body help">
          <h3>다른 리눅스 서버에서 명령으로 올리고 받기</h3>
          <pre>{`curl -O ${base}/api/cli.py
python3 cli.py ls                           # 보관함 목록 (b번호=폴더, f번호=파일)
python3 cli.py get gemma4_cp3 -o ./models   # 폴더 구조 그대로 받기
python3 cli.py get gemma4_cp3 --zip         # zip 하나로 받기
python3 cli.py put ./final_adapter          # 폴더를 폴더로 올리기
python3 cli.py put ./big.bin                # 파일 올리기`}</pre>
          <h3>curl 만으로</h3>
          <pre>{`curl -L -OJ ${base}/api/files/by-name/report.pdf/download
curl -L -OJ ${base}/api/bundles/by-name/gemma4_cp3/download   # zip
curl -C - -OJ ${base}/api/files/12/download                      # 이어받기
curl -T big.bin "${base}/api/files/upload?name=big.bin"`}</pre>
          <p className="muted-note">API 문서: <code>{base}/api/docs</code></p>
        </div>
      </div>
    </div>
  )
}
