import { useRef } from 'react'
import type { BundleEntry } from '../upload/bundleUploader'

type Props = {
  onFiles: (files: File[]) => void // 낱개 파일
  onBundle: (name: string, entries: BundleEntry[]) => void // 폴더 하나 = 보관함 항목 하나
}

// 운영체제가 만드는 의미 없는 파일은 올리지 않는다
const IGNORED = new Set(['.DS_Store', 'Thumbs.db', 'desktop.ini'])

/** 폴더 안의 항목을 전부 읽는다. readEntries 는 한 번에 일부만 주므로 빈 배열이 올 때까지 반복 */
async function readAll(reader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  const all: FileSystemEntry[] = []
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((res, rej) => reader.readEntries(res, rej))
    if (!batch.length) return all
    all.push(...batch)
  }
}

/** 항목(파일/폴더)을 재귀로 훑어 {파일, 상대경로} 목록에 담는다 */
async function walk(entry: FileSystemEntry, prefix: string, out: BundleEntry[]): Promise<void> {
  if (IGNORED.has(entry.name)) return
  if (entry.isFile) {
    const file = await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej))
    out.push({ file, relPath: prefix + entry.name })
  } else if (entry.isDirectory) {
    const children = await readAll((entry as FileSystemDirectoryEntry).createReader())
    for (const c of children) await walk(c, prefix + entry.name + '/', out)
  }
}

/** 끌어다 놓은 항목을 읽는다: 낱개 파일은 그대로, 폴더는 폴더 하나 = 보관함 항목 하나.
 *  화면 어디에 놓아도 App 이 이 함수로 처리한다. */
export async function readDrop(dt: DataTransfer, onFiles: Props['onFiles'], onBundle: Props['onBundle']): Promise<void> {
  // 주의: dataTransfer 는 첫 await 이후에는 비워지므로 항목을 먼저 동기적으로 뽑아 둔다
  const entries = Array.from(dt.items)
    .map((it) => it.webkitGetAsEntry())
    .filter((x): x is FileSystemEntry => !!x)
  if (!entries.length) {
    const files = Array.from(dt.files).filter((f) => !IGNORED.has(f.name))
    if (files.length) onFiles(files)
    return
  }
  const singles: File[] = []
  for (const entry of entries) {
    if (entry.isDirectory) {
      // 폴더 이름이 폴더 이름, 안쪽 경로가 폴더 안 상대 경로
      const list: BundleEntry[] = []
      const children = await readAll((entry as FileSystemDirectoryEntry).createReader())
      for (const c of children) await walk(c, '', list)
      if (list.length) onBundle(entry.name, list)
    } else if (entry.isFile && !IGNORED.has(entry.name)) {
      singles.push(await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej)))
    }
  }
  if (singles.length) onFiles(singles)
}

/** 파일 업로드: 버튼으로 고르거나, 화면 아무 곳에나 끌어다 놓는다 (놓기는 App 에서 처리) */
export default function DropZone({ onFiles, onBundle }: Props) {
  const fileRef = useRef<HTMLInputElement>(null)
  const dirRef = useRef<HTMLInputElement>(null)

  // "폴더 선택" 버튼: 파일마다 webkitRelativePath 가 "폴더명/하위/파일" 형태로 온다
  const handleDirPicked = (files: FileList | null) => {
    if (!files?.length) return
    const list: BundleEntry[] = []
    let top = ''
    for (const f of Array.from(files)) {
      if (IGNORED.has(f.name)) continue
      const parts = (f.webkitRelativePath || f.name).split('/')
      top = parts[0]
      list.push({ file: f, relPath: parts.slice(1).join('/') || f.name })
    }
    if (list.length) onBundle(top || '폴더', list)
  }

  return (
    <div className="dropzone">
      <div className="icon">📦</div>
      <div className="drop-txt">
        <h3>화면 아무 곳에나 파일·폴더를 놓으세요</h3>
        <p>폴더는 한 항목(zip)으로, 끊기면 이어서 올립니다.</p>
      </div>
      <div className="drop-actions">
        <button className="btn primary" onClick={() => fileRef.current?.click()}>파일 선택</button>
        <button className="btn" onClick={() => dirRef.current?.click()}>폴더 선택</button>
        <input
          ref={fileRef} type="file" multiple hidden
          onChange={(e) => { if (e.target.files?.length) onFiles(Array.from(e.target.files)); e.target.value = '' }}
        />
        <input
          ref={dirRef} type="file" hidden multiple
          {...({ webkitdirectory: '' } as Record<string, string>)}
          onChange={(e) => { handleDirPicked(e.target.files); e.target.value = '' }}
        />
      </div>
    </div>
  )
}
