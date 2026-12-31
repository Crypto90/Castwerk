import { useMemo, useState, type DragEvent } from 'react'
import { post as send } from '../api'
import { fileAddress } from '../installation'
import { t } from '../language'
import { AccountBadge, PostStatus, ProjectSelect, useFinisher, useProjectFilter } from '../members'
import { go } from '../route'
import { useStore } from '../store'
import { useLive } from '../stream'
import { addDays, clockTime, dayKey, monday, showDay, showMoment, toUtc, weekday } from '../time'
import type { Post, Target } from '../types'
import { Icon, Segmented, useNow } from '../ui'
import { NoAccounts, NotConnected } from './Composer'

type View = 'week' | 'month' | 'list'
const URGENT = ['waiting', 'uncertain', 'failed', 'missed']

/** Everything a human has to look at, newest first. With an account that has moved to a project of others, only somebody there can do something.
 *  `account` is the one of the store. */
export const openWork = (posts: Post[], account: (id: number) => unknown): { post: Post; target: Target }[] =>
  posts.flatMap((post) => post.targets.filter((target) => URGENT.includes(target.status) && account(target.account_id)).map((target) => ({ post, target })))

/** A draft without a time, or with one that has passed, so that it has no place in the plan any more. */
const stale = (post: Post, now: number) => post.state === 'draft' && (!post.scheduled_at || Date.parse(post.scheduled_at) < now)

const headline = (post: Post) => post.title || post.text.trim().split('\n')[0] || (post.media.length ? t('Media without text') : t('Empty post'))

export function Planner() {
  const store = useStore()
  const tz = store.settings.timezone
  const now = useNow()
  const today = dayKey(new Date(now), tz)
  const [view, setView] = useState<View>(() => (localStorage.getItem('view') as View) || (innerWidth < 760 ? 'list' : 'week'))
  const [cursor, setCursor] = useState(today)
  const [brandId, setBrandId] = useProjectFilter()
  const finisher = useFinisher()

  const posts = useMemo(() => store.posts.filter((post) => !brandId || post.brand_id === brandId), [store.posts, brandId])
  const byDay = useMemo(() => {
    const days = new Map<string, Post[]>()
    for (const post of posts) {
      if (!post.scheduled_at) continue
      const key = dayKey(post.scheduled_at, tz)
      days.set(key, [...(days.get(key) ?? []), post])
    }
    for (const list of days.values()) list.sort((a, b) => a.scheduled_at!.localeCompare(b.scheduled_at!))
    return days
  }, [posts, tz])
  const drafts = posts.filter((post) => stale(post, now))
  const work = openWork(posts, store.account)
  const forStream = posts.filter((post) => post.state === 'live')
  const mine = forStream.filter((post) => post.targets.every((target) => store.account(target.account_id))) // the ones that this person may send
  const sendNow = () => confirm(mine.length === 1 ? t('Send this post right now, without waiting for your stream?') : t('Send these {count} posts right now, without waiting for your stream?', { count: mine.length }))
    && store.act(async () => {
      const { posts } = await send<{ posts: number }>('/live/now', { posts: mine.map((post) => post.id) })
      store.say(!posts ? t('It has just gone out by itself') : store.state.pause ? t('Saved. It goes out when the pause ends') : t('On its way'))
      await store.reload('posts')
    })

  const choose = (next: View) => {
    localStorage.setItem('view', next)
    setView(next)
  }
  const step = (direction: number) => {
    if (view !== 'month') return setCursor(addDays(cursor, 7 * direction))
    const [year, month] = cursor.split('-').map(Number)
    setCursor(new Date(Date.UTC(year, month - 1 + direction, 1)).toISOString().slice(0, 10))
  }
  const drop = (day: string, time?: string) => (event: DragEvent) => {
    event.preventDefault()
    const post = store.posts.find((item) => item.id === Number(event.dataTransfer.getData('text/castwerk')))
    if (!post) return
    const at = toUtc(day, time ?? (post.scheduled_at ? clockTime(post.scheduled_at, tz) : '12:00'), tz)
    store.act(() => send(`/posts/${post.id}/move`, { scheduled_at: at.toISOString() }), t('Moved to {moment}', { moment: showMoment(at.toISOString(), tz) }))
  }

  const first = view === 'week' ? monday(cursor) : cursor
  const range = view === 'month' ? showDay(cursor, { month: 'long', year: 'numeric' })
    : view === 'week' ? `${showDay(first, { day: 'numeric', month: 'short' })} – ${showDay(addDays(first, 6), { day: 'numeric', month: 'short', year: 'numeric' })}` : ''

  if (!store.accounts.length && !store.posts.length)
    return <NoAccounts title={t('Connect your first account')}>{t('Sign in to your platforms once. After that you write a post here, choose where it goes and when, and Castwerk publishes it.')}</NoAccounts>

  return (
    <>
      <div className="top">
        <h1>{view === 'list' ? t('Planner') : range}</h1>
        <ProjectSelect all value={brandId} onChange={setBrandId} />
        {view !== 'list' && (
          <div className="row" style={{ gap: 4 }}>
            <button className="btn icon" aria-label={t('Earlier')} onClick={() => step(-1)}><Icon name="left" /></button>
            <button className="btn" onClick={() => setCursor(today)}>{t('Today')}</button>
            <button className="btn icon" aria-label={t('Later')} onClick={() => step(1)}><Icon name="right" /></button>
          </div>
        )}
        <Segmented label={t('View')} value={view} onChange={choose} options={[['week', t('Week')], ['month', t('Month')], ['list', t('List')]]} />
        <a className="btn main-action in-nav" href="#/compose"><Icon name="plus" />{t('New post')}</a>
      </div>

      {work.length > 0 && (
        <section aria-label={t('Needs you')}>
          <ul className="needs">
            {work.slice(0, 6).map(({ post, target }) => (
              <li key={target.id}>
                <AccountBadge account_id={target.account_id} size={28} />
                <div className="grow">
                  <div className="clip" style={{ fontWeight: 600 }}>{headline(post)}</div>
                  <div className="small muted clip">{store.account(target.account_id)?.label}: {target.error || (target.status === 'waiting' && finisher(target, post.brand_id)) || target.hint}</div>
                </div>
                <PostStatus post={post} targets={[target]} value={target.status} />
                <a className="btn small" href={`#/post/${post.id}`}>{target.status === 'waiting' && !finisher(target, post.brand_id) ? t('Finish it') : t('Look at it')}</a>
              </li>
            ))}
            {work.length > 6 && <li className="small muted">{t('and {count} more in the list view', { count: work.length - 6 })}</li>}
          </ul>
        </section>
      )}

      {forStream.length > 0 && (
        <section className="agenda">
          <div>
            <div className="row" style={{ paddingBottom: 6 }}><h3 className="grow" style={{ padding: 0 }}>{t('When you go live')}</h3>{mine.length > 0 && <button type="button" className="btn small quiet" onClick={sendNow}>{t('Send now')}</button>}</div>
            {store.brands.filter((brand) => forStream.some((post) => post.brand_id === brand.id)).map((brand) => <ForStream key={brand.id} brand={brand.id} posts={forStream.filter((post) => post.brand_id === brand.id)} />)}
          </div>
        </section>
      )}
      {view === 'week' && <Week first={first} today={today} byDay={byDay} drop={drop} brandId={brandId} />}
      {view === 'month' && <Month cursor={cursor} today={today} byDay={byDay} drop={drop} onDay={(day) => { setCursor(day); choose('week') }} />}
      {view === 'list' && <Agenda byDay={byDay} today={today} now={now} />}

      {drafts.length > 0 && (
        <section className="agenda">
          <div><h3>{t('Drafts')}</h3>{drafts.map((post) => <Line key={post.id} post={post} />)}</div>
        </section>
      )}
    </>
  )
}

/** Every project has a stream of its own. */
function ForStream({ brand, posts }: { brand: number; posts: Post[] }) {
  const [live] = useLive(brand)
  return (
    <>
      {posts.map((post) => <Line key={post.id} post={post} />)}
      <NotConnected live={live} />
      {live?.note && <p className="small muted" style={{ paddingTop: 6 }}>{live.note}</p>}
    </>
  )
}

type Days = Map<string, Post[]>
type Drop = (day: string, time?: string) => (event: DragEvent) => void

/** Highlights a day while a post is dragged over it. */
function useOver() {
  const [over, setOver] = useState('')
  return {
    over,
    zone: (key: string, onDrop: (event: DragEvent) => void) => ({
      onDragOver: (event: DragEvent) => { event.preventDefault(); setOver(key) },
      onDragLeave: (event: DragEvent) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setOver('') },
      onDrop: (event: DragEvent) => { event.stopPropagation(); setOver(''); onDrop(event) },
    }),
  }
}

const dragging = (post: Post) => ({
  draggable: !['running', 'done', 'uncertain', 'waiting'].includes(post.state),
  onDragStart: (event: DragEvent) => {
    event.dataTransfer.setData('text/castwerk', String(post.id))
    event.dataTransfer.effectAllowed = 'move'
  },
})

function Week({ first, today, byDay, drop, brandId }: { first: string; today: string; byDay: Days; drop: Drop; brandId: number }) {
  const store = useStore()
  const tz = store.settings.timezone
  const { over, zone } = useOver()
  const brands = store.brands.filter((brand) => !brandId || brand.id === brandId)
  const now = clockTime(new Date(), tz)
  return (
    <div className="week">
      {Array.from({ length: 7 }, (_, index) => {
        const day = addDays(first, index)
        const posts = byDay.get(day) ?? []
        const free = day < today ? [] : brands.flatMap((brand) =>
          brand.slots
            .filter((slot) => slot.weekday === index && (day > today || slot.time > now))
            .filter((slot) => !posts.some((post) => post.brand_id === brand.id && clockTime(post.scheduled_at!, tz) === slot.time))
            .map((slot) => ({ time: slot.time, brand })))
        const items = [...posts.map((post) => ({ time: clockTime(post.scheduled_at!, tz), post, brand: undefined })), ...free.map((slot) => ({ ...slot, post: undefined }))]
          .sort((a, b) => a.time.localeCompare(b.time))
        return (
          <section key={day} className={`day ${day < today ? 'past' : ''} ${day === today ? 'today' : ''} ${over === day ? 'over' : ''}`} {...zone(day, drop(day))}>
            <header>
              <b>{Number(day.slice(8))}</b>{showDay(day, { weekday: 'short' })}
              {day >= today && <button className="btn quiet icon small add" aria-label={t('New post on {day}', { day: showDay(day, { weekday: 'long', day: 'numeric', month: 'long' }) })} onClick={() => go(`compose?day=${day}`)}><Icon name="plus" size={16} /></button>}
            </header>
            {items.map((item) => item.post
              ? <Card key={`p${item.post.id}`} post={item.post} />
              : (
                <button key={`s${item.brand!.id}${item.time}`} className="free" title={t('Free posting time of {brand}', { brand: item.brand!.name })}
                  onClick={() => go(`compose?day=${day}&time=${item.time}&brand=${item.brand!.id}`)}
                  onDrop={zone(day, drop(day, item.time)).onDrop}>
                  {t('{time} free', { time: item.time })}
                </button>
              ))}
          </section>
        )
      })}
    </div>
  )
}

const colorOf = (color?: string) => ({ '--brand': color ?? 'var(--line)' }) as React.CSSProperties

/** The picture of a post: the cover that was chosen for its video, or its first file. */
const face = ({ file }: ReturnType<typeof useStore>, { media, targets }: Post) => targets.map(({ options }) => file((options.cover as number) || 0)).find(Boolean) ?? file(media[0])

function Card({ post }: { post: Post }) {
  const store = useStore()
  const cover = face(store, post)
  return (
    <button className={`card ${post.state === 'done' ? 'done' : ''}`} style={colorOf(store.brand(post.brand_id)?.color)} onClick={() => go(`post/${post.id}`)} {...dragging(post)}>
      <span className="time">{clockTime(post.scheduled_at!, store.settings.timezone)}{post.repeat && <Icon name="repeat" size={13} />}<span style={{ marginLeft: 'auto' }}>{post.state !== 'scheduled' && <PostStatus post={post} />}</span></span>
      {cover && <img className="shot" src={fileAddress(cover.id, 'thumb')} alt="" loading="lazy" draggable={false} />}
      <span className="what">{headline(post)}</span>
      <Where post={post} />
    </button>
  )
}

const Where = ({ post }: { post: Post }) => post.targets.length > 0 && <span className="where">{post.targets.map((target) => <AccountBadge key={target.id} account_id={target.account_id} size={20} />)}</span>

function Month({ cursor, today, byDay, drop, onDay }: { cursor: string; today: string; byDay: Days; drop: Drop; onDay: (day: string) => void }) {
  const store = useStore()
  const { over, zone } = useOver()
  const first = `${cursor.slice(0, 7)}-01`
  const start = monday(first)
  const count = Math.ceil((weekday(first) + new Date(Number(cursor.slice(0, 4)), Number(cursor.slice(5, 7)), 0).getDate()) / 7) * 7
  return (
    <div className="month">
      {Array.from({ length: 7 }, (_, index) => <div key={index} className="name">{showDay(addDays(start, index), { weekday: 'short' })}</div>)}
      {Array.from({ length: count }, (_, index) => {
        const day = addDays(start, index)
        const posts = byDay.get(day) ?? []
        return (
          <div key={day} className={`${day.slice(0, 7) === cursor.slice(0, 7) ? '' : 'other'} ${day === today ? 'today' : ''} ${over === day ? 'over' : ''}`} {...zone(day, drop(day))}>
            <button className="num" onClick={() => onDay(day)} aria-label={showDay(day, { day: 'numeric', month: 'long' })}>{Number(day.slice(8))}</button>
            {posts.slice(0, 4).map((post) => (
              <button key={post.id} className="mini" style={colorOf(store.brand(post.brand_id)?.color)} onClick={() => go(`post/${post.id}`)} {...dragging(post)}>
                <b>{clockTime(post.scheduled_at!, store.settings.timezone)}</b><span className="clip">{headline(post)}</span>
              </button>
            ))}
            {posts.length > 4 && <button className="num" onClick={() => onDay(day)}>{t('{count} more', { count: posts.length - 4 })}</button>}
          </div>
        )
      })}
    </div>
  )
}

function Agenda({ byDay, today, now }: { byDay: Days; today: string; now: number }) {
  const [past, setPast] = useState(false)
  const listed = (day: string) => byDay.get(day)!.filter((post) => !stale(post, now))
  const days = [...byDay.keys()].filter((day) => listed(day).length).sort()
  const shown = past ? days.filter((day) => day < today).reverse() : days.filter((day) => day >= today)
  return (
    <div className="agenda">
      <Segmented label={t('Time span')} value={past ? 'past' : 'next'} onChange={(value) => setPast(value === 'past')} options={[['next', t('Coming up')], ['past', t('History')]]} />
      {!shown.length && <p className="muted">{past ? t('Nothing was published yet.') : t('Nothing is planned.')}</p>}
      {shown.map((day) => {
        const name = showDay(day, { weekday: 'long', day: 'numeric', month: 'long' })
        return (
          <div key={day}>
            <h3>{day === today ? t('Today, {day}', { day: name }) : name}</h3>
            {listed(day).map((post) => <Line key={post.id} post={post} />)}
          </div>
        )
      })}
    </div>
  )
}

function Line({ post }: { post: Post }) {
  const store = useStore()
  const time = post.scheduled_at && !stale(post, Date.now())
  const cover = face(store, post)
  return (
    <button className="line" style={colorOf(store.brand(post.brand_id)?.color)} onClick={() => go(`post/${post.id}`)}>
      <b className={time ? '' : 'small'}>{time ? clockTime(post.scheduled_at!, store.settings.timezone) : post.state === 'live' ? t('Live') : t('Draft')}</b>
      {cover ? <img src={fileAddress(cover.id, 'thumb')} alt="" loading="lazy" /> : <span className="blank" />}
      <span className="grow" style={{ display: 'grid', gap: 5 }}><span className="clip">{headline(post)}</span><span className="row" style={{ gap: 9 }}><Where post={post} />{store.state.names && post.made_by && <span className="small muted clip">{t('by {name}', { name: post.made_by })}</span>}</span></span>
      {(post.state === 'draft' ? time : post.state !== 'scheduled') && <PostStatus post={post} />}
    </button>
  )
}
