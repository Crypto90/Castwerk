import { useCallback, useEffect, useState } from 'react'
import { del, get, post as send } from '../api'
import { GoneTile } from '../Dropzone'
import { fileAddress } from '../installation'
import { t, type Text } from '../language'
import { BrowserScreen, PhoneScreen } from '../Live'
import { withScheme } from '../link'
import { AccountBadge, PostStatus, useConnects, useFinisher } from '../members'
import { useOpened } from '../opened'
import { Facts, PostPreview, surface } from '../Preview'
import { go } from '../route'
import { useStore } from '../store'
import { useLive } from '../stream'
import { clockTime, showMoment } from '../time'
import type { Account, LogLine, Post, PostType, Target } from '../types'
import { Badge, Empty, Field, Icon, Sheet } from '../ui'
import { forget } from './Composer'

const REPEATS: Record<string, Text> = {
  daily: 'Repeats: every day', weekdays: 'Repeats: Monday to Friday', weekly: 'Repeats: every week', biweekly: 'Repeats: every two weeks', monthly: 'Repeats: every month',
}

/** Less room inside of the buttons on a phone, so that all three fit in one row. */
const FOOT = { paddingInline: 'min(14px, 2.4vw)' }

/** How wide the preview is. A video page needs more room than a phone. */
const WIDTH = { tall: 300, card: 380, watch: 440 }

export function PostSheet({ id, onClose }: { id: number; onClose: () => void }) {
  const store = useStore()
  const post = store.posts.find((item) => item.id === id)
  const [chosen, choose] = useState(0)
  const [live] = useLive(post?.brand_id)
  if (!post) return <Sheet title={t('Post')} onClose={onClose}><Empty title={t('This post no longer exists')}><p>{t('It was deleted, moved to a project that you are not in, or it is over and older than the last 500 posts.')}</p></Empty></Sheet>
  const started = post.targets.some((target) => ['running', 'done', 'uncertain', 'waiting'].includes(target.status))
  const duplicate = async () => {
    let copy: Post | undefined
    if (await store.act(async () => { copy = await send<Post>(`/posts/${id}/duplicate`); await store.reload('posts') }, t('Copied as a draft'))) go(`compose/${copy!.id}`)
  }
  // It counts for the limits of its account, and those are not for an editor to get around.
  const counts = !store.may(post.brand_id, 'manager') && post.targets.some((target) => target.committed_at && Date.now() - Date.parse(target.committed_at) < 86_400_000)
  const remove = async () => {
    if (confirm(started ? t('Remove this post from Castwerk? What is already online stays online.') : t('Delete this post?')) && (await store.act(() => del(`/posts/${id}`), t('Post deleted')))) {
      forget(id)
      onClose()
    }
  }
  // The accounts of other projects have no preview, because the server says nothing about them.
  const shown = post.targets.flatMap((target) => {
    const account = store.account(target.account_id)
    const type = store.platform(account?.platform ?? '')?.types.find((item) => item.key === target.post_type)
    return account && type ? [{ target, account, type }] : []
  })
  const active = shown.find(({ target }) => target.id === chosen) ?? shown[0]
  // The account that somebody has chosen stands next to its preview.
  const targets = [...post.targets].sort((a, b) => Number(b.id === chosen) - Number(a.id === chosen))
  const { text, title, link, media } = post
  const own = (active?.target.options ?? {}) as { text?: string; title?: string; link?: string } // what is different for this account
  // One short line stands in the preview already, and there is nothing else to read.
  const said = active && surface(active.account.platform, active.type.key) === 'card' && !title && !link && !own.title && !own.link && /^.{0,60}$/u.test(own.text ?? text)
  return (
    <Sheet
      title={post.state === 'live' ? t('When you go live') : post.scheduled_at ? showMoment(post.scheduled_at, store.settings.timezone) : t('Draft')} wide={active ? 1040 : 760} onClose={onClose}
      footer={
        <>
          {!counts && <button className="btn quiet danger" style={{ ...FOOT, marginRight: 'auto' }} onClick={remove}>{t('Delete')}</button>}
          <button className="btn" style={FOOT} onClick={duplicate}><Icon name="copy" size={17} />{t('Duplicate')}</button>
          {!started && <a className="btn main-action" style={FOOT} href={`#/compose/${id}`}>{t('Edit')}</a>}
        </>
      }
    >
      {counts && <p className="small muted">{t('For 24 hours, only a manager can delete this post. Until then it counts for the limits of its account.')}</p>}
      {shown.length > 1 && (
        <div className="tabs" role="tablist" aria-label={t('Preview')}>
          {shown.map(({ target, account, type }) => (
            <button key={target.id} role="tab" aria-selected={target === active.target} onClick={() => choose(target.id)}><Badge platform={store.platform(account.platform)} size={18} />{account.label}, {type.label}</button>
          ))}
        </div>
      )}
      <div className={active ? `shown ${shown.length > 1 ? 'below-tabs' : ''}` : ''} style={active && ({ '--view': `${Math.max(...shown.map(({ account, type }) => WIDTH[surface(account.platform, type.key)]))}px` } as React.CSSProperties)}>
        {active && <PostPreview key={active.target.id} account={active.account} type={active.type} text={text} title={title} link={link} media={media} options={active.target.options} live={post.state === 'live' ? live : undefined} />}
        <div className="stack">
          <div>{targets.map((target) => (store.account(target.account_id) ? <TargetRow key={target.id} post={post} target={target} facts={target === active?.target ? active : undefined} /> : <ForeignRow key={target.id} post={post} target={target} />))}</div>
          {!post.targets.length && <p className="muted">{t('No account is selected yet.')}</p>}
          {post.state === 'live' && <p className="small muted row"><Icon name="repeat" size={15} />{post.on_live === 'once' ? t('Goes out once, when your next stream starts') : t('Goes out every time your stream starts')}</p>}
          {post.repeat && <p className="small muted row"><Icon name="repeat" size={15} />{t(REPEATS[post.repeat])}</p>}
          {store.state.names && post.made_by && <p className="small muted">{t('Written by {name}', { name: post.made_by })}</p>}
          {!said && <Words key={active?.target.id} title={own.title || title} text={own.text ?? text} link={own.link || link} />}
          {!active && media.length > 0 && (
            <div className="tiles" style={{ gridTemplateColumns: 'repeat(auto-fill, 84px)' }}>
              {media.map((file, index) => store.gone(file) ? <GoneTile key={index} /> : <div key={index} className="tile"><img src={fileAddress(file, 'thumb')} alt="" /></div>)}
            </div>
          )}
        </div>
      </div>
    </Sheet>
  )
}

/** The whole text as it was written. A long one starts folded, because the preview shows its beginning already. */
function Words({ title, text, link }: { title: string; text: string; link: string }) {
  const [open, setOpen] = useState(false)
  const long = text.length > 420 || text.split('\n').length > 7
  if (!title && !text && !link) return null
  return (
    <section className="stack tight">
      <span className="label">{t('Text')}</span>
      {title && <h3>{title}</h3>}
      {text && <p className={`pre ${long && !open ? 'folded' : ''}`}>{text}</p>}
      {long && <button type="button" className="btn small" style={{ justifySelf: 'start' }} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t('Show less') : t('Show the whole text')}</button>}
      {link && <a href={link} target="_blank" rel="noreferrer">{link}</a>}
    </section>
  )
}

/** The account belongs to a project in which this person is no member, so the server answers nothing about it. */
function ForeignRow({ post, target }: { post: Post; target: Target }) {
  return (
    <article className="target">
      <div className="row">
        <AccountBadge account_id={target.account_id} size={30} />
        <div className="grow" style={{ fontWeight: 600 }}>{t('An account of another project')}</div>
        <PostStatus post={post} targets={[target]} value={post.state === 'live' && target.status === 'draft' ? 'live' : target.status} />
      </div>
      <p className="small muted">{t('Only somebody who is in that project too can do something here.')}</p>
    </article>
  )
}

function TargetRow({ post, target, facts }: { post: Post; target: Target; /** Of the account whose preview is open */ facts?: { account: Account; type: PostType } }) {
  const store = useStore()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const account = store.account(target.account_id)
  const platform = store.platform(account?.platform ?? '')
  const type = platform?.types.find((item) => item.key === target.post_type)
  const method = type?.method ?? platform?.method
  const status = target.status

  const run = async (path: string, done?: string, body?: unknown) => {
    setBusy(true)
    const ok = await store.act(async () => { await send(`/targets/${target.id}/${path}`, body); await store.reload('posts', 'accounts') }, done)
    setBusy(false)
    return ok
  }
  const visible = method === 'browser' ? !!account?.window : method === 'phone'
  const connects = useConnects()(account ?? { brand_id: 0, platform: '' }, target.post_type)
  const somebody = useFinisher()(target, post.brand_id) // who presses the button, if it is not this person
  // Somebody else can be faster, or take away the role. Then the row says how it stands, and what was open for it closes.
  const answerable = ['waiting', 'uncertain', 'failed', 'missed'].includes(status)
  const [live, setLive] = useOpened<boolean>(() => (!somebody && ['waiting', 'running'].includes(status)) || undefined, () => false)
  const [confirming, setConfirming] = useOpened<boolean>(() => answerable || undefined, () => false)
  const ready = visible && !!target.shot && !target.error // it is filled in already, and not only its time has come
  const own = target.options.media as number[] | undefined
  const rehearsed = ['draft', 'queued'].includes(status) && !target.error && !!target.shot
  // The limits of an account and a second try move a post to a later time than the planned one.
  const later = status === 'queued' && !target.error && target.due_at && Math.abs(Date.parse(target.due_at) - Date.parse(post.scheduled_at ?? target.due_at)) >= 60_000
  return (
    <article className="target">
      <div className="row">
        <Badge platform={platform} size={30} />
        <div className="grow"><div className="clip" style={{ fontWeight: 600 }}>{account?.label}</div><div className="small muted">{platform?.name}, {type?.label ?? target.post_type}</div></div>
        <PostStatus post={post} targets={[target]} value={post.state === 'live' && status === 'draft' ? 'live' : status === 'running' && target.resume ? 'filling' : status} />
      </div>
      {own && (own.length > 0 || post.media.length > 0) && <p className="small muted">{!own.length ? t('Goes out without the images and videos of the post') : own.length === 1 ? t('Has its own file instead of those of the post') : t('Has its own {count} files instead of those of the post', { count: own.length })}</p>}
      {status === 'queued' && store.state.pause && Date.parse(target.due_at!) <= Date.now() && <p className="note warn">{t('Castwerk is paused. This goes out when the pause ends.')}</p>}
      {later && <p className="note warn">{t('Later than planned: {moment} at the earliest.', { moment: showMoment(target.due_at!, store.settings.timezone) })}{target.hint && ` ${target.hint}`}</p>}
      {target.error && <p className={`note ${status === 'queued' ? 'warn' : status === 'cancelled' ? '' : 'bad'}`}>{target.error}{status === 'queued' && target.due_at && ` ${t('Next try at {time}.', { time: clockTime(target.due_at, store.settings.timezone) })}`}</p>}
      {status === 'waiting' && somebody
        ? <p className="note">{somebody}</p>
        : target.error && status !== 'uncertain' && account?.status === 'needs_login' && !connects.mine ? <p className="small muted">{connects.who}</p>
        : target.hint && !later && <p className="small muted">{target.hint}</p>}
      {target.url && <a className="row" style={{ gap: 6 }} href={target.url} target="_blank" rel="noreferrer"><Icon name="out" size={15} /><span className="clip">{target.url}</span></a>}

      <div className="row wrap">
        {status === 'waiting' && visible && !somebody && <button className={`btn small ${ready ? 'main-action' : ''}`} onClick={() => setLive(true)}><Icon name={method === 'phone' ? 'phone' : 'window'} size={16} />{method === 'phone' ? t('Open the phone') : t('Open the window')}</button>}
        {method !== 'token' && !somebody && ['waiting', 'queued', 'failed', 'missed'].includes(status) && <button className={`btn small ${status === 'waiting' && !ready ? 'main-action' : ''}`} disabled={busy} onClick={() => run('assist', t('Filling it in for you'))}>{status === 'waiting' && target.shot ? t('Fill in again') : t('Fill in, I press the button')}</button>}
        {answerable && <button className="btn small" disabled={busy} onClick={() => setConfirming(true)}>{t('It is online')}</button>}
        {['waiting', 'uncertain'].includes(status) && <button className="btn small" disabled={busy} onClick={() => run('confirm', undefined, { posted: false })}>{t('It is not online')}</button>}
        {['failed', 'missed', 'cancelled'].includes(status) && <button className="btn small" disabled={busy} onClick={() => run('retry', store.state.pause ? t('It goes out when the pause ends') : t('Trying again'))}>{t('Post it now')}</button>}
        {['draft', 'queued', 'failed', 'missed', 'cancelled'].includes(status) && <button className="btn small" disabled={busy} title={t('Do everything except the last click and show a picture')} onClick={() => run('rehearse', t('Rehearsal started'))}>{t('Rehearse')}</button>}
        {['queued', 'waiting', 'failed', 'missed'].includes(status) && <button className="btn small quiet" disabled={busy} onClick={() => run('cancel', t('Skipped'))}>{t('Skip this one')}</button>}
        {status !== 'draft' || target.shot || target.hint || target.error ? <button className="btn small quiet" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t('Hide log') : t('Show log')}</button> : null}
      </div>
      {open && <Log target={target} />}
      {!open && rehearsed && (
        <a className="proof" href={`/api/shots/${target.shot}`} target="_blank" rel="noreferrer">
          <img src={`/api/shots/${target.shot}`} alt="" />
          <span className="small">{t('This is how {platform} looked at the last rehearsal, before the last click', { platform: platform?.name ?? '' })}</span>
        </a>
      )}
      {facts && <Facts account={facts.account} type={facts.type} text={post.text} title={post.title} link={post.link} media={post.media} options={target.options} />}

      {live && (
        <Sheet title={t('{account}: finish the post', { account: account?.label ?? '' })} wide={1180} onClose={() => setLive(false)} footer={
          <>
            <button className="btn" onClick={() => run('confirm', undefined, { posted: false }).then((ok) => ok && setLive(false))}>{t('I did not post it')}</button>
            <button className="btn main-action" onClick={() => run('confirm', t('Marked as posted'), { posted: true }).then((ok) => ok && setLive(false))}>{t('I posted it')}</button>
          </>
        }>
          {method === 'phone' ? <PhoneScreen accountId={target.account_id} /> : <BrowserScreen accountId={target.account_id} />}
        </Sheet>
      )}
      {confirming && <Confirm onClose={() => setConfirming(false)} onDone={async (url) => (await run('confirm', t('Marked as posted'), { posted: true, url })) && setConfirming(false)} />}
    </article>
  )
}

function Confirm({ onClose, onDone }: { onClose: () => void; onDone: (url: string) => void }) {
  const [url, setUrl] = useState('')
  return (
    <Sheet title={t('Mark as posted')} onClose={onClose} footer={<button className="btn main-action" onClick={() => onDone(withScheme(url))}>{t('It is online')}</button>}>
      <Field label={t('Address of the post')} help={t('Optional, so you find it again later')}>{(field) => <input id={field} className="input" type="url" autoFocus placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />}</Field>
    </Sheet>
  )
}

function Log({ target }: { target: Target }) {
  const store = useStore()
  const { onEvent } = store
  const [lines, setLines] = useState<LogLine[] | null>(null)
  const load = useCallback(() => void get<LogLine[]>(`/targets/${target.id}/log`).then(setLines, () => {}), [target.id])
  useEffect(() => {
    load()
    return onEvent((event) => event.target === target.id && load())
  }, [load, onEvent, target.id])
  const shot = target.shot || lines?.findLast((line) => line.shot)?.shot
  if (!lines) return <p className="muted small">{t('Loading …')}</p>
  return (
    <div className="stack">
      {lines.length ? <ul className="logs">{lines.map((line) => <li key={line.id}><span className="muted" title={showMoment(line.at, store.settings.timezone)}>{clockTime(line.at, store.settings.timezone)}</span><span className={line.level}>{line.message}</span></li>)}</ul> : <p className="muted small">{t('Nothing happened yet.')}</p>}
      {shot && <a className="shotlink" href={`/api/shots/${shot}`} target="_blank" rel="noreferrer"><img src={`/api/shots/${shot}`} alt={t('What Castwerk saw last')} /></a>}
    </div>
  )
}
