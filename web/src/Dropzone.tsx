import { useMemo, useRef, useState, type ReactNode } from 'react'
import { fileAddress } from './installation'
import { t } from './language'
import { ProjectSelect, useProjectFilter } from './members'
import { go } from './route'
import { filesOf, useStore } from './store'
import { seconds } from './time'
import type { Kind, Media } from './types'
import { Icon } from './ui'
import { add, cancel, useUploads } from './uploads'

const TYPES = '.jpg,.jpeg,.png,.webp,.heic,.heif,.hif,.avif,.gif,.mp4,.mov,.m4v,.webm,.mkv,.pdf'

/** Upload area for the library of a project, or for a post, or for one account (`pick`) of a post. */
export function Dropzone({ brand, post = '', pick = '', children }: { brand: number; post?: string; pick?: string; children?: ReactNode }) {
  const store = useStore()
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const uploads = useUploads(post, pick)
  const [running] = uploads
  const take = (files: File[]) => add(files, brand, post, pick, store)
  const name = running?.source.name ?? ''
  // The editor brings the picture back to this place. Only a stored post has a number in its name.
  const design = () => go(`design?${new URLSearchParams({ post: post.replace(/\D/g, ''), pick, brand: String(brand) })}`)

  return (
    <div
      className={`drop ${over ? 'over' : ''}`}
      onDragOver={(event) => { if (event.dataTransfer.types.includes('Files')) { event.preventDefault(); setOver(true) } }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => { event.preventDefault(); setOver(false); take([...event.dataTransfer.files]) }}
    >
      {running ? (
        <>
          <span className="clip" style={{ maxWidth: '100%' }}>{running.share < 1 ? t('Uploading {name}', { name }) : t('Reading {name}', { name })}{uploads.length > 1 && `, ${uploads.length === 2 ? t('then 1 more file') : t('then {count} more files', { count: uploads.length - 1 })}`}</span>
          <progress value={running.share} max={1} aria-label={t('Upload')} style={{ width: 'min(300px, 100%)', accentColor: 'var(--signal)' }} />
          <button type="button" className="btn quiet small" onClick={() => cancel(post, pick)}>{t('Stop the upload')}</button>
        </>
      ) : (
        <>
          <span>{t('Drop images, videos or a PDF here')}</span>
          <div className="row wrap" style={{ justifyContent: 'center' }}>
            <button type="button" className="btn small" onClick={() => input.current?.click()}>{t('Choose files')}</button>
            {children}
            {post && <button type="button" className="btn small" onClick={design}>{t('Make a picture')}</button>}
          </div>
        </>
      )}
      <input ref={input} type="file" multiple hidden accept={TYPES} onChange={(event) => { const files = [...(event.target.files ?? [])]; event.target.value = ''; take(files) }} />
    </div>
  )
}

export const pages = (item: Media) => (item.pages === 1 ? t('1 page') : t('{count} pages', { count: item.pages }))

export function Tile({ item, onClick, pressed, children }: { item: Media; onClick?: () => void; pressed?: boolean; children?: ReactNode }) {
  const picture = <img src={fileAddress(item.id, 'thumb')} alt={item.name} loading="lazy" draggable={false} />
  const foot = <span className="foot"><span>{item.kind === 'document' ? 'PDF' : `${item.width}×${item.height}`}</span>{item.kind === 'document' && <span>{pages(item)}</span>}{item.kind === 'video' && <span>{seconds(item.duration)}</span>}</span>
  if (!onClick) return <div className="tile">{picture}{foot}{children}</div>
  return <button type="button" className="tile" style={{ padding: 0 }} aria-pressed={pressed} title={item.name} onClick={onClick}>{picture}{foot}{children}{pressed && <span className="round corner" style={{ background: 'var(--signal)' }}><Icon name="plus" /></span>}</button>
}

/** In place of a file that was deleted, or that this person may not see any more. */
export const GoneTile = ({ children }: { children?: ReactNode }) => <div className="tile gone"><span>{t('Not there any more')}</span>{children}</div>

/** The files somebody can use, of one project or of all. Those of a project that is not theirs are there because a post uses them. */
export function useFiles(brand: number): Media[] {
  const { media, posts, file, may } = useStore()
  const files = useMemo(() => {
    const others = [...new Set(posts.flatMap(filesOf))].flatMap((id) => file(id) ?? []).filter((item) => !may(item.brand_id))
    return [...media, ...others].sort((a, b) => b.id - a.id)
  }, [media, posts, file, may])
  return brand ? files.filter((item) => item.brand_id === brand) : files
}

/** The library starts with the newest files. */
export function OlderFiles() {
  const store = useStore()
  const [busy, setBusy] = useState(false)
  if (!store.older) return null
  const load = async () => {
    setBusy(true)
    await store.act(store.loadOlder)
    setBusy(false)
  }
  return <button type="button" className="btn" style={{ justifySelf: 'center' }} disabled={busy} onClick={load}>{busy ? t('Loading …') : t('Show older files')}</button>
}

/** Something to choose in a sheet. It starts with the files of this project. */
export function Choices({ brand, kind, chosen, onChoose }: { brand: number; kind?: Kind; chosen?: number[]; onChoose: (id: number) => void }) {
  const { media } = useStore()
  const [only, setOnly] = useProjectFilter((media.some((item) => item.brand_id === brand && (!kind || item.kind === kind)) ? brand : 0))
  const files = useFiles(only).filter((item) => !kind || item.kind === kind)
  return (
    <>
      <ProjectSelect all value={only} onChange={setOnly} />
      {files.length > 0 && <div className="tiles">{files.map((item) => <Tile key={item.id} item={item} pressed={chosen?.includes(item.id)} onClick={() => onChoose(item.id)} />)}</div>}
      <OlderFiles />
    </>
  )
}
