import { useEffect, useMemo, useRef } from 'react'
import { put } from './api'
import { t, type Text } from './language'
import { NoProject } from './members'
import { go, useRoute } from './route'
import { useStore } from './store'
import { Icon, Toasts, useNow, type IconName } from './ui'
import { Accounts } from './pages/Accounts'
import { Composer } from './pages/Composer'
import { DesignPage } from './pages/Design'
import { Library } from './pages/Library'
import { Planner, openWork } from './pages/Planner'
import { PostSheet } from './pages/PostSheet'
import { SettingsPage } from './pages/Settings'
import type { Account } from './types'

const PAGES: [string, Text, IconName][] = [
  ['plan', 'Planner', 'plan'], ['compose', 'New post', 'write'], ['media', 'Media', 'media'], ['accounts', 'Accounts', 'people'], ['settings', 'Settings', 'gear'],
]

/** Somebody else can take away a role or a project at any moment. What was open for it closes then, and this says why. */
function useLosses() {
  const { me, brands, say } = useStore()
  const before = useRef({ me, brands })
  useEffect(() => {
    const old = before.current
    before.current = { me, brands }
    if (old.me.owner && !me.owner) return say(t('You are not an owner any more.'), true)
    for (const { id, name } of old.brands) {
      if (!brands.some((brand) => brand.id === id)) {
        if (me.owner || me.projects[id]) say(t('The project “{name}” was deleted.', { name }))
        else say(t('You are not in the project “{name}” any more.', { name }), true)
      } else if (old.me.projects[id] === 'manager' && me.projects[id] === 'editor') say(t('You are an editor in “{name}” now. A manager looks after its accounts and settings.', { name }), true)
    }
  }, [me, brands, say])
}

export function Shell({ onSignedOut }: { onSignedOut: () => void }) {
  const store = useStore()
  const { page, id, query } = useRoute()
  const running = store.posts.flatMap((post) => post.targets).filter((target) => target.status === 'running')
  const waiting = useMemo(() => openWork(store.posts, store.account).length, [store.posts, store.accounts])
  // The phone belongs to the owner, and a manager gets no window where it is not closed off.
  const connects = ({ brand_id, platform }: Account) => {
    const method = store.platform(platform)?.method
    return store.me.owner || (store.may(brand_id, 'manager') && (method === 'token' || (method === 'browser' && !!store.state.locked)))
  }
  const needLogin = store.accounts.filter((account) => account.status === 'needs_login' && connects(account)).length
  useLosses()
  const lost = !store.brands.length // not in any project, so there is nothing to see
  const now = useNow()
  const shown = page === 'post' ? 'plan' : page === 'design' ? 'media' : page
  const title = t(PAGES.find(([name]) => name === shown)?.[1] ?? 'Planner')

  useEffect(() => {
    document.title = `${waiting ? `(${waiting}) ` : ''}${title} · Castwerk`
  }, [title, waiting])
  useEffect(() => { scrollTo(0, 0) }, [shown])

  const resume = () => store.act(async () => { await put('/settings', { pause: false }); await store.reload('settings', 'state') }, t('Running again'))
  const onAir = running.map((target) => store.platform(store.account(target.account_id)?.platform ?? '')?.name).filter(Boolean).join(', ')
  return (
    <div className="shell">
      <aside className="desk">
        <div className="logo"><img src="/icon.svg" alt="" />Castwerk</div>
        <nav className="nav" aria-label={t('Main')}>
          {PAGES.filter(([name]) => !lost || name === 'plan' || name === 'settings').map(([name, label, icon]) => (
            <a key={name} href={`#/${name}`} aria-current={shown === name ? 'page' : undefined}>
              <Icon name={icon} />{t(label)}
              {name === 'plan' && waiting > 0 && <span className="count" title={t('Posts that need you')}>{waiting}</span>}
              {name === 'accounts' && needLogin > 0 && <span className="count" title={t('Accounts to sign in to')}>{needLogin}</span>}
            </a>
          ))}
        </nav>
        <div className="lamp">
          <div role="status">
            {running.length > 0 ? <><strong><span className="bulb on" />{running.every((target) => target.resume) ? t('Filling in') : t('On air')}</strong>{onAir}</>
              : store.state.pause ? <><strong><span className="bulb off" />{t('Paused')}</strong>{t('Nothing goes out')}</>
              : <strong><span className="bulb ready" />{t('Ready')}</strong>}
          </div>
          {!running.length && !store.state.pause && nextUp(store.posts, now)}
        </div>
      </aside>
      <main className="main">
        {store.offline && <p className="offline" role="alert">{t('The connection to Castwerk is lost. Trying again …')}</p>}
        {store.state.pause && (
          <div className="paused" role="status">
            <span className="grow"><b>{t('Paused.')}</b> {store.me.owner ? t('Nothing goes out until you end the pause.') : t('Nothing goes out until the owner of this Castwerk ends the pause.')}</span>
            {store.me.owner && <button className="btn small" onClick={resume}><Icon name="play" size={16} />{t('End the pause')}</button>}
          </div>
        )}
        {shown === 'settings' ? <SettingsPage onSignedOut={onSignedOut} />
          : lost ? <NoProject />
          : shown === 'compose' ? <Composer key={id || 'new'} id={Number(id) || 0} query={query} />
          : page === 'design' ? <DesignPage key={id || 'new'} id={Number(id) || 0} query={query} />
          : shown === 'media' ? <Library />
          : shown === 'accounts' ? <Accounts />
          : <Planner />}
      </main>
      {page === 'post' && !lost && <PostSheet id={Number(id)} onClose={() => go('plan')} />}
      <Toasts />
    </div>
  )
}

function nextUp(posts: { state: string; scheduled_at: string | null }[], now: number) {
  const next = Math.min(...posts.filter((post) => post.state === 'scheduled' && post.scheduled_at).map((post) => Date.parse(post.scheduled_at!)).filter((at) => at > now))
  if (!Number.isFinite(next)) return t('Nothing planned')
  const minutes = Math.round((next - now) / 60000)
  if (minutes < 60) return t('Next post in {count} min', { count: Math.max(1, minutes) })
  if (minutes < 2880) return t('Next post in {count} h', { count: Math.round(minutes / 60) })
  return t('Next post in {count} days', { count: Math.round(minutes / 1440) })
}
