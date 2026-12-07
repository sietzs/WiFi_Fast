import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'

// 확인창에 보여줄 내용
type ConfirmOptions = {
  title?: string
  message: ReactNode
  confirmText?: string // 확인 버튼 글자 (기본 '확인')
  cancelText?: string // 취소 버튼 글자 (기본 '취소')
  danger?: boolean // true 면 확인 버튼을 빨간색(삭제 등)으로
}

type ConfirmFn = (opts: ConfirmOptions) => Promise<boolean>

const Ctx = createContext<ConfirmFn | null>(null)

/** window.confirm 대신 쓰는 확인 모달. 다른 모달과 같은 카드 스타일을 쓴다.
 *  사용: const confirm = useConfirm();  if (!(await confirm({ message: '삭제할까요?', danger: true }))) return */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [opts, setOpts] = useState<ConfirmOptions | null>(null)
  const resolver = useRef<((v: boolean) => void) | null>(null)

  const confirm = useCallback<ConfirmFn>((o) => {
    return new Promise<boolean>((resolve) => {
      resolver.current = resolve
      setOpts(o)
    })
  }, [])

  const close = (v: boolean) => {
    resolver.current?.(v)
    resolver.current = null
    setOpts(null)
  }

  // Esc = 취소
  useEffect(() => {
    if (!opts) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') close(false) }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [opts])

  return (
    <Ctx.Provider value={confirm}>
      {children}
      {opts && (
        <div className="modal-bg confirm-bg">
          <div className="modal card confirm" role="alertdialog" aria-modal="true">
            <div className="card-head">
              <h2>{opts.danger ? '⚠' : 'ℹ'} {opts.title ?? '확인'}</h2>
            </div>
            <div className="card-body confirm-body">{opts.message}</div>
            <div className="confirm-actions">
              {/* 위험한 작업은 취소 버튼에 포커스를 둬서 Enter 로 실수 삭제되지 않게 한다 */}
              <button className="btn" autoFocus={!!opts.danger} onClick={() => close(false)}>{opts.cancelText ?? '취소'}</button>
              <button className={`btn ${opts.danger ? 'danger-solid' : 'primary'}`} autoFocus={!opts.danger} onClick={() => close(true)}>
                {opts.confirmText ?? '확인'}
              </button>
            </div>
          </div>
        </div>
      )}
    </Ctx.Provider>
  )
}

export function useConfirm(): ConfirmFn {
  const fn = useContext(Ctx)
  if (!fn) throw new Error('ConfirmProvider 안에서만 useConfirm 을 쓸 수 있습니다')
  return fn
}
