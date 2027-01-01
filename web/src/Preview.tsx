import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { GoneTile, pages } from './Dropzone'
import { fileAddress } from './installation'
import { t } from './language'
import { holdsLink } from './link'
import { useStore } from './store'
import { example } from './stream'
import { bytes, decimal, seconds } from './time'
import type { Account, LiveState, Media, Options, PostType } from './types'
import { answersOf, Badge, Icon } from './ui'

/** What goes to one account: the content of the post, and in `options` whatever is different there. */
type Shown = { account: Account; type: PostType; text: string; title: string; link: string; media: number[]; options: Options }

/** The settings of the account and those of the post, which win. The server puts them together in the same way. */
const settings = ({ account, options }: Pick<Shown, 'account' | 'options'>): Options =>
  Object.fromEntries([account.options, options].flatMap((part) => Object.entries(part).filter(([, value]) => value !== null && value !== undefined && value !== '')))

/** How a site shows a post: over the whole screen of a phone, below a wide player, or in the feed. */
type Surface = 'tall' | 'watch' | 'card'
export function surface(platform: string, type: string): Surface {
  if (platform === 'tiktok' || ['reel', 'short', 'spotlight', 'story'].includes(type)) return 'tall'
  return platform === 'youtube' && type === 'video' ? 'watch' : 'card'
}

/** These have no links in what they show, so the drivers leave a link out. */
const LINKLESS = ['instagram', 'snapchat']
/** Where the files stand above the text */
const FILES_FIRST = ['instagram', 'pinterest', 'telegram', 'kofi']
/** Where a line with only --- starts the next part */
const THREADS = ['x', 'threads', 'bluesky', 'mastodon']
/** After how many lines the feed cuts a text, roughly. */
const LINES: Record<string, number> = { instagram: 2, pinterest: 2, linkedin: 3, facebook: 5 }

export function PostPreview({ live, onPlace, ...shown }: Shown & { /** Only for a post that waits for the stream */ live?: LiveState; /** Where the link sticker was moved to, if it can be moved here */ onPlace?: (place: string) => void }) {
  const store = useStore()
  const [page, setPage] = useState(0)
  const { account, type } = shown
  const { platform } = account
  const options = settings(shown)
  const ids = (shown.options.media as number[] | undefined) ?? shown.media
  const files = type.rule.max_count ? ids.map((id) => store.file(id)).filter((item) => item !== undefined) : []
  const at = Math.min(page, files.length - 1)
  const item = files[at]
  const written = [(shown.options.text as string | undefined) ?? shown.text, (options.title as string) || shown.title, String(options.question ?? ''), (options.link as string) || shown.link]
  const [whole, title, question, link] = written.map((part) => example(part, live))
  const text = type.max_text > 0 || type.needs_text ? whole : ''
  const heading = type.options.some((option) => option.key === 'title') ? title : ''
  const answers = type.options.some((option) => option.kind === 'answers') ? answersOf(options).filter((answer) => answer.trim()).map((answer) => example(answer, live)) : []
  const added = link && !LINKLESS.includes(platform) && type.key !== 'story' && !holdsLink(text, link) ? link : ''
  const kind = surface(platform, type.key)
  const cover = item?.kind === 'video' && type.options.some((option) => option.key === 'cover') ? store.file(options.cover as number) : undefined
  const second = Number(String(options.cover_at ?? '').replace(',', '.'))
  const who = account.handle || account.label

  const frame = item && shape(type, item, (options.fit as string) || 'auto', files[0])
  const stage = item && frame ? (
    <div className="frame" style={{ aspectRatio: 'var(--shape)', '--shape': kind === 'tall' ? 9 / 16 : kind === 'watch' ? 16 / 9 : frame.aspect } as React.CSSProperties}>
      {item.kind === 'video'
        ? <Film key={item.id} item={item} how={frame.how} cover={cover} at={type.options.some((option) => option.key === 'cover_at') && second > 0 ? second : 0} loop={kind === 'tall'} />
        : <Still item={item} how={frame.how} />}
      {item.kind === 'document' && <span className="pages">{pages(item)}</span>}
      {files.length > 1 && (
        <>
          <span className="pages">{at + 1} / {files.length}</span>
          {at > 0 && <button type="button" className="round turn" style={{ left: 8 }} aria-label={t('The file before')} onClick={() => setPage(at - 1)}><Icon name="left" /></button>}
          {at < files.length - 1 && <button type="button" className="round turn" style={{ right: 8 }} aria-label={t('The next file')} onClick={() => setPage(at + 1)}><Icon name="right" /></button>}
        </>
      )}
    </div>
  ) : ids.length > 0 && type.rule.max_count > 0 && ids.every(store.gone) ? <div style={{ width: 112, margin: '0 auto' }}><GoneTile /></div> : null
  const poll = answers.length > 0 && (
    <>
      {question && <b className="asks">{question}</b>}
      <ul className="poll">{answers.map((answer, index) => <li key={index}>{answer}</li>)}</ul>
    </>
  )
  const filled = [whole, title, question, link].join() !== written.join() && <p className="copy small muted" style={{ paddingTop: 8 }}>{t('With an example instead of your real stream')}</p>
  const name = <><Badge platform={store.platform(platform)} size={kind === 'tall' ? 26 : 30} /><b className="clip">{who}</b></>

  if (kind === 'tall') {
    const story = type.key === 'story'
    // YouTube shows only the title over a Short, the text is behind it. Without a title it takes the first line.
    const short = platform === 'youtube' ? title || text.split('\n')[0] : text
    const more = [platform === 'youtube' && title, text, added].filter(Boolean).join(platform === 'youtube' ? '\n\n' : '\n')
    return (
      <section className="phone tall" aria-label={t('Preview')}>
        {stage ?? <div className="frame" style={{ aspectRatio: 9 / 16 }} />}
        <div className={`veil ${story ? 'story' : ''}`}>
          {story && <i className="passed" />}
          {story && <div className="row by">{name}</div>}
          {story && platform === 'instagram' && link && item?.kind === 'image' && (
            <Sticker text={String(options.link_text ?? '').trim() || link.replace(/^https?:\/\/(www\.)?/, '').split('/')[0]} at={String(options.link_at ?? '') || String(type.options.find((option) => option.key === 'link_at')?.default)} onPlace={onPlace} />
          )}
          {!story && (
            <>
              <div className="rail" aria-hidden><Icon name="heart" size={24} /><Icon name="talk" size={24} /><Icon name="send" size={24} /><Icon name="more" size={24} /></div>
              <div className="words">
                <div className="row by">{name}</div>
                {heading && platform !== 'youtube' && <b>{heading}</b>}
                {more && <Cut short={short} text={more} lines={platform === 'youtube' || platform === 'tiktok' ? 2 : 1} />}
              </div>
            </>
          )}
        </div>
        {filled}
      </section>
    )
  }

  if (kind === 'watch') {
    const first = title || text.split('\n')[0]
    return (
      <section className="phone watch" aria-label={t('Preview')}>
        {stage}
        <div className="copy" style={{ paddingTop: 12 }}>
          {first ? <b className="headline">{first}</b> : !stage && <span className="muted">{t('Nothing to show yet.')}</span>}
          <div className="row" style={{ padding: '10px 0' }}>{name}</div>
          {(text || added) && <div className="about"><Cut text={[text, added].filter(Boolean).join('\n')} lines={3} /></div>}
        </div>
        {filled}
      </section>
    )
  }

  const parts = THREADS.includes(platform) && type.key === 'post' ? text.split(/\n[^\S\n]*---[^\S\n]*(?=\n|$)/).map((part) => part.trim()).filter(Boolean) : [text]
  if (!parts.length) parts.push('')
  const place = platform === 'reddit' && options.subreddit ? `r/${String(options.subreddit).replace(/^\/?r\//, '')}` : ''
  const words = (part: string, last: boolean) => (
    <Cut text={[part, last && added].filter(Boolean).join('\n')} lines={LINES[platform] ?? 12} lead={platform === 'instagram' ? who : undefined} />
  )
  const [first, ...rest] = parts
  const said = (first || (added && !rest.length) || heading) && (
    <div className="copy" style={{ paddingTop: stage && FILES_FIRST.includes(platform) ? 11 : 0 }}>
      {heading && <b className={platform === 'reddit' ? 'headline' : undefined} style={{ display: 'block' }}>{heading}</b>}
      {(first || (added && !rest.length)) && words(first, !rest.length)}
    </div>
  )
  return (
    <section className="phone" aria-label={t('Preview')}>
      <div className="head">
        <Badge platform={store.platform(platform)} size={30} />
        <div className="grow"><div className="clip" style={{ fontWeight: 650 }}>{place || who}</div><div className="small muted clip">{place ? who : type.label}</div></div>
      </div>
      {FILES_FIRST.includes(platform) ? <>{stage}{said}</> : <>{said}{stage}</>}
      {poll && <div className="copy" style={{ paddingTop: said || stage ? 12 : 0 }}>{poll}</div>}
      {rest.map((part, index) => <div key={index} className="copy part-of">{words(part, index === rest.length - 1)}</div>)}
      {!said && !stage && !poll && <div className="copy muted">{t('Nothing to show yet.')}</div>}
      {filled}
    </section>
  )
}

/** Instagram shows its own things above and below. The same numbers are in the driver, platforms/_business.py. */
const [HIGHEST, LOWEST] = [13, 87]
const ARROWS: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }

/** The link sticker of a story, as large as on the real one. `at` is its middle, in percent from the left and from the top. */
function Sticker({ text, at, onPlace }: { text: string; at: string; onPlace?: (place: string) => void }) {
  const [held, setHeld] = useState<{ x: number; y: number; from: [number, number] } | null>(null)
  const [left, top] = at.split(',').map(Number)
  const { x, y } = held ?? { x: left || 0, y: top || 0 }
  const inside = (box: HTMLElement, x: number, y: number) => {
    const edge = Math.ceil((box.offsetWidth / box.parentElement!.offsetWidth) * 50) + 1
    return { x: Math.round(Math.max(edge, Math.min(x, 100 - edge))), y: Math.round(Math.max(HIGHEST, Math.min(y, LOWEST))) }
  }
  const style = { '--x': x, '--y': Math.max(HIGHEST, Math.min(y, LOWEST)) } as React.CSSProperties
  const inner = <><Icon name="link" size={14} /><span className="clip">{text}</span></>
  if (!onPlace) return <span className="sticker" style={style}>{inner}</span>

  const press = (event: PointerEvent<HTMLButtonElement>) => {
    if (event.button) return
    event.currentTarget.setPointerCapture(event.pointerId)
    setHeld({ ...inside(event.currentTarget, x, y), from: [event.clientX, event.clientY] })
  }
  const move = (event: PointerEvent<HTMLButtonElement>) => {
    if (!held) return
    const wide = event.currentTarget.parentElement!.offsetWidth
    const to = inside(event.currentTarget, left + ((event.clientX - held.from[0]) / wide) * 100, top + ((event.clientY - held.from[1]) / wide) * (900 / 16))
    setHeld({ ...to, x: Math.abs(to.x - 50) < 3 ? 50 : to.x, from: held.from }) // the middle is easy to hit
  }
  const release = () => {
    if (held && `${held.x},${held.y}` !== at) onPlace(`${held.x},${held.y}`)
    setHeld(null)
  }
  const step = (event: KeyboardEvent<HTMLButtonElement>) => {
    const way = ARROWS[event.key]
    if (!way) return
    event.preventDefault()
    const far = event.shiftKey ? 5 : 1
    const to = inside(event.currentTarget, x + way[0] * far, y + way[1] * far)
    onPlace(`${to.x},${to.y}`)
  }
  return (
    <>
      {held?.x === 50 && <i className="middle" />}
      <button
        type="button" className={`sticker ${held ? 'held' : ''}`} style={style} title={t('Drag it to where you want it')} aria-label={t('Link sticker “{text}”. The arrow keys move it.', { text })}
        onPointerDown={press} onPointerMove={move} onPointerUp={release} onPointerCancel={() => setHeld(null)} onKeyDown={step}
      >{inner}</button>
    </>
  )
}

function Still({ item, how }: { item: Media; how: How }) {
  return (
    <>
      {how === 'blur' && <img className="blur" src={fileAddress(item.id, 'thumb')} alt="" />}
      <img className={how === 'crop' ? 'fill' : ''} src={fileAddress(item.id, item.kind === 'document' ? 'thumb' : 'file')} alt="" />
    </>
  )
}

/** A video, and what stands for it until somebody plays it: a picture of its own, a chosen second, or the beginning. */
function Film({ item, how, cover, at, loop }: { item: Media; how: How; cover?: Media; at: number; loop: boolean }) {
  const ref = useRef<HTMLVideoElement>(null)
  const [begun, setBegun] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [muted, setMuted] = useState(false)
  const [now, setNow] = useState(0)
  const [broken, setBroken] = useState(false) // not every browser plays every file, but its picture is always there
  const toggle = () => {
    const video = ref.current!
    if (!video.paused) return video.pause()
    if (!begun) video.currentTime = 0
    setBegun(true)
    void video.play().catch(() => {})
  }
  return (
    <>
      {how === 'blur' && <img className="blur" src={fileAddress(item.id, 'thumb')} alt="" />}
      {broken
        ? <img src={fileAddress(item.id, 'thumb')} alt="" />
        : (
          // The address says which moment to show. At 0 exactly, some browsers show nothing.
          <video
            ref={ref} className={how === 'crop' ? 'fill' : ''} src={`${fileAddress(item.id, 'file')}#t=${at || 0.01}`} preload="metadata" playsInline loop={loop} muted={muted}
            onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onTimeUpdate={(event) => setNow(event.currentTarget.currentTime)} onError={() => setBroken(true)}
          />
        )}
      {cover && !begun && <><img className="blur" src={fileAddress(cover.id, 'thumb')} alt="" /><img src={fileAddress(cover.id, 'file')} alt="" /></>}
      {!broken && <button type="button" className="press" aria-label={playing ? t('Pause') : t('Play')} onClick={toggle}>{!playing && <span className="disc"><Icon name="play" size={26} /></span>}</button>}
      {begun && !broken && <button type="button" className="round sound" aria-label={muted ? t('Sound on') : t('Sound off')} onClick={() => setMuted(!muted)}><Icon name={muted ? 'mute' : 'sound'} /></button>}
      {begun && !broken && <input type="range" className="seek" aria-label={t('Place in the video')} min={0} max={item.duration || 1} step={0.1} value={now} onChange={(event) => { ref.current!.currentTime = Number(event.target.value) }} />}
      {!begun && !loop && <span className="lasts">{seconds(item.duration)}</span>}
    </>
  )
}

/** A text as a site cuts it, without its empty lines, and all of it after a click. `short` stands there first when it is not the beginning of the text. */
function Cut({ text, short = text, lines, lead }: { text: string; short?: string; lines: number; lead?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [long, setLong] = useState(false)
  useLayoutEffect(() => {
    const box = ref.current!
    const look = () => setLong(box.scrollHeight > box.clientHeight + 2)
    look()
    const watch = new ResizeObserver(look)
    watch.observe(box)
    return () => watch.disconnect()
  }, [short, lines, open])
  return (
    <div className={`cut ${open ? 'open' : ''}`}>
      <div ref={ref} className="said" style={open ? undefined : { WebkitLineClamp: lines }}>{lead && <b>{lead} </b>}<Rich text={open ? text : short.replace(/\n\s*\n/g, '\n')} /></div>
      {(open || long || short !== text) && <button type="button" className="plain" onClick={() => setOpen(!open)}>{open ? t('less') : t('more')}</button>}
    </div>
  )
}

const MARKED = /https?:\/\/\S+|[#@][\p{L}\d_.]*[\p{L}\d_]/gu
/** Addresses, hashtags and names in color. In me@example.com and example.com/#top there are none. */
function Rich({ text }: { text: string }) {
  const parts: ReactNode[] = []
  let from = 0
  for (const { 0: found, index } of text.matchAll(MARKED)) {
    if (/[\p{L}\d&/.]$/u.test(text.slice(Math.max(0, index - 2), index))) continue // older Safari has no lookbehind
    parts.push(text.slice(from, index), <span key={index} className="marked">{found}</span>)
    from = index + found.length
  }
  return <>{parts}{text.slice(from)}</>
}

/** What is set for one account, in words. The switches stand together, also those that are off, so that nobody has to wonder. */
export function Facts(shown: Shown) {
  const store = useStore()
  const { account, type } = shown
  const options = settings(shown)
  const files = (type.rule.max_count ? (shown.options.media as number[] | undefined) ?? shown.media : []).map((id) => store.file(id)).filter((item) => item !== undefined)
  const [item] = files
  const rows: [string, ReactNode][] = []
  const switches: Record<'on' | 'off', string[]> = { on: [], off: [] }
  if (files.length === 1) rows.push([t('File'), [item.kind === 'document' ? pages(item) : `${item.width}×${item.height}`, item.kind === 'video' && seconds(item.duration), bytes(item.size)].filter(Boolean).join(', ')])
  if (files.length > 1) rows.push([t('Files'), String(files.length)])
  for (const { key, kind, label, choices, default: usual } of type.options) {
    const value = options[key] ?? usual
    if (kind === 'switch') switches[value ? 'on' : 'off'].push(label)
    else if (key === 'cover') {
      if (item?.kind !== 'video') continue
      const second = Number(String(options.cover_at ?? '').replace(',', '.'))
      rows.push([label, value ? store.file(value as number)?.name ?? t('Not there any more') : second > 0 ? t('Second {second} of the video', { second: decimal(second) }) : account.platform === 'youtube' ? t('YouTube chooses one') : t('The beginning of the video')])
    } else if (kind !== 'place' && !['cover_at', 'title', 'question', 'answers'].includes(key) && value) { // the preview shows these
      rows.push([label, kind === 'select' ? choices.find((choice) => choice.value === String(value))?.label ?? String(value) : Array.isArray(value) ? value.join(', ') : String(value)])
    }
  }
  if (switches.on.length) rows.push([t('Switched on'), switches.on.join(', ')])
  if (switches.off.length) rows.push([t('Switched off'), <span className="muted">{switches.off.join(', ')}</span>])
  if (!rows.length) return null
  return <dl className="set">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
}

type How = 'keep' | 'blur' | 'crop'
/** The same decision the server makes when it prepares the file. */
export function shape({ rule }: Pick<PostType, 'rule'>, item: Media, fit: string, first = item): { aspect: number; how: How } {
  const aspect = item.width / item.height || 1
  if (item.kind === 'document') return { aspect, how: 'keep' }
  if (rule.alike && item !== first) {
    const goal = shape({ rule }, first, 'auto').aspect
    return Math.abs(aspect / goal - 1) <= 0.01 || fit === 'none' ? { aspect, how: 'keep' } : { aspect: goal, how: fit === 'crop' ? 'crop' : 'blur' }
  }
  const fits = (!rule.min_aspect || aspect >= rule.min_aspect * 0.99) && (!rule.max_aspect || aspect <= rule.max_aspect * 1.01)
  if (fits || fit === 'none') return { aspect, how: 'keep' }
  return { aspect: rule.target_aspect || (rule.min_aspect && aspect < rule.min_aspect ? rule.min_aspect : rule.max_aspect), how: fit === 'crop' ? 'crop' : 'blur' }
}
