import { useRef, useState, type FormEvent, type ReactNode } from 'react'
import { post as send, put } from '../api'
import { t, type Text } from '../language'
import { PhoneForm } from '../Live'
import { ProjectSelect, useUsualProject } from '../members'
import { useRoute } from '../route'
import { useStore } from '../store'
import { setTheme, theme } from '../theme'
import { decimal, deviceZone, sameClock, zoneName } from '../time'
import type { Brand, Person, Settings, State } from '../types'
import { Field, Icon, Segmented, Sheet, Switch } from '../ui'
import { Backup } from './Backup'
import { People, usePeople } from './People'
import { NameAndColor, ProjectSettings } from './Project'

export function SettingsPage({ onSignedOut }: { onSignedOut: () => void }) {
  const store = useStore()
  const { id } = useRoute() // "#/settings/2" shows this project
  const usual = useUsualProject()
  const [chosen, setChosen] = useState(Number(id))
  const brand = store.brand(chosen) ?? usual
  const people = usePeople()
  const project = useRef<HTMLDivElement>(null)
  return (
    <>
      <div className="top"><h1>{t('Settings')}</h1></div>
      <div className="stack" style={{ gap: 18, maxWidth: 860 }}>
        <You onSignedOut={onSignedOut} alone={store.me.owner && people?.length === 1} />
        {brand && (
          <>
            <div ref={project} className="row wrap part">
              <h2>{store.brands.length > 1 ? t('Project') : <span className="brandline"><span className="swatch" style={{ background: brand.color }} />{brand.name}</span>}</h2>
              <ProjectSelect value={brand.id} onChange={setChosen} />
            </div>
            <ProjectSettings key={brand.id} brand={brand} shared={!!people?.some((person) => person.projects[brand.id])} />
          </>
        )}
        {store.me.owner && <ThisCastwerk people={people} onProject={(id) => { setChosen(id); project.current?.scrollIntoView() }} />}
      </div>
    </>
  )
}

const Line = ({ title, help, children }: { title: string; help?: string; children: ReactNode }) => (
  <div className="row wrap">
    <div className="grow" style={{ minWidth: 180 }}><h3>{title}</h3>{help && <p className="small muted">{help}</p>}</div>
    {children}
  </div>
)

/** `alone`: nobody else is here, so nobody has to know that there are names. */
function You({ onSignedOut, alone }: { onSignedOut: () => void; alone: boolean }) {
  const { act, me, reload, state } = useStore()
  const [typed, setTyped] = useState<string>()
  const name = typed ?? me.name
  const [look, setLook] = useState(theme)
  const [changing, setChanging] = useState(false)
  const signOut = async () => { if (await act(() => send('/logout'))) onSignedOut() }
  const rename = (event: FormEvent) => { event.preventDefault(); act(async () => { await put('/me', { name }); await reload('state'); setTyped(undefined) }, t('Saved')) }
  // Texts are fixed when they are drawn, so a new language needs a new page.
  const speak = async (language: State['language']) => { if (language !== state.language && (await act(() => put('/me', { language })))) location.reload() }
  return (
    <>
      <div className="row part"><h2 className="grow">{t('You')}</h2><button className="btn small" onClick={signOut}>{t('Sign out')}</button></div>
      <section className="panel stack" style={{ gap: 18 }}>
        {!alone && (
          <form onSubmit={rename}>
            <Line title={t('Name')} help={t('You sign in with it')}>
              <input className="input" style={{ width: 200 }} required maxLength={80} autoComplete="off" aria-label={t('Name')} value={name} onChange={(e) => setTyped(e.target.value)} />
              <button className="btn" disabled={!name.trim() || name.trim() === me.name}>{t('Save')}</button>
            </Line>
          </form>
        )}
        <Line title={t('Language')}><Segmented label={t('Language')} value={state.language} onChange={speak} options={[['', t('Automatic')], ['en', 'English'], ['de', 'Deutsch']]} /></Line>
        <Line title={t('Appearance')} help={t('Remembered on this device')}><Segmented label={t('Appearance')} value={look} onChange={(next) => { setTheme(next); setLook(next) }} options={[['auto', t('Automatic')], ['light', t('Light')], ['dark', t('Dark')]]} /></Line>
        <Line title={t('Password')}><button className="btn" onClick={() => setChanging(true)}>{t('Change password')}</button></Line>
      </section>
      {changing && <PasswordSheet onClose={() => setChanging(false)} />}
    </>
  )
}

function PasswordSheet({ onClose }: { onClose: () => void }) {
  const { act } = useStore()
  const [value, setValue] = useState({ current: '', password: '' })
  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (await act(() => send('/password', value), t('Password changed. Other devices are signed out.'))) onClose()
  }
  return (
    <Sheet title={t('Change password')} onClose={onClose} footer={<button className="btn main-action" form="new-password">{t('Change password')}</button>}>
      <form id="new-password" className="stack" onSubmit={save}>
        <Field label={t('Current password')}>{(id) => <input id={id} className="input" type="password" autoFocus required autoComplete="current-password" value={value.current} onChange={(e) => setValue({ ...value, current: e.target.value })} />}</Field>
        <Field label={t('New password')} help={t('At least 10 characters')}>{(id) => <input id={id} className="input" type="password" required minLength={10} autoComplete="new-password" value={value.password} onChange={(e) => setValue({ ...value, password: e.target.value })} />}</Field>
      </form>
    </Sheet>
  )
}

/** What belongs to the whole installation, for the owner alone. */
function ThisCastwerk({ people, onProject }: { people?: Person[]; onProject: (id: number) => void }) {
  const store = useStore()
  const save = (change: Partial<Settings>, done = t('Saved')) => store.act(async () => { await put('/settings', change); await store.reload('settings', 'state', 'posts') }, done)
  return (
    <>
      <div className="part"><h2>{t('This Castwerk')}</h2></div>
      <section className="panel"><Switch label={t('Pause everything')} help={t('Nothing is published until you turn this off. Posts that become too old meanwhile are marked as missed.')} checked={store.settings.pause} onChange={(pause) => save({ pause }, pause ? t('Paused') : t('Running again'))} /></section>
      {people && <People people={people} />}
      <NewProject onDone={onProject} />
      <General save={save} />
      <section className="panel stack">
        <h2>{t('Android phone')}</h2>
        <p className="muted small">{t('Some stories can only be posted from an app. Castwerk uses a phone in your network, an emulator or BlueStacks for them. Turn on wireless debugging in the developer options of the phone. For BlueStacks on the same computer, turn on Android Debug Bridge and use host.docker.internal:5555. An account can also have a phone of its own, see “Phone” on its card.')}</p>
        <PhoneForm />
      </section>
      <Backup />
      <About shared={!!people && people.length > 1} />
    </>
  )
}

function NewProject({ onDone }: { onDone: (id: number) => void }) {
  const { act, reload } = useStore()
  const [draft, setDraft] = useState<{ name: string; color: string } | null>(null)
  const save = async (event: FormEvent) => {
    event.preventDefault()
    let made: Brand | undefined
    if (await act(async () => { made = await send<Brand>('/brands', draft); await reload('brands') }, t('Project added'))) {
      setDraft(null)
      onDone(made!.id)
    }
  }
  return (
    <section className="panel stack">
      <div className="row wrap"><h2 className="grow">{t('Projects')}</h2><button className="btn small" onClick={() => setDraft({ name: '', color: '#2f7de1' })}><Icon name="plus" size={16} />{t('Add a project')}</button></div>
      <p className="muted small">{t('A business, a channel, a client: every project has its own accounts, posts, posting times and messages.')}</p>
      {draft && (
        <Sheet title={t('New project')} onClose={() => setDraft(null)} footer={<button className="btn main-action" form="new-project" disabled={!draft.name.trim()}>{t('Save')}</button>}>
          <form id="new-project" onSubmit={save}><NameAndColor fresh {...draft} onChange={(change) => setDraft({ ...draft, ...change })} /></form>
        </Sheet>
      )}
    </section>
  )
}

function General({ save }: { save: (change: Partial<Settings>) => void }) {
  const store = useStore()
  const [draft, setDraft] = useState(store.settings)
  const { timezone, grace_minutes, cache_gb } = draft
  const set = (change: Partial<Settings>) => setDraft({ ...draft, ...change })
  const zones = Intl.supportedValuesOf('timeZone')
  const here = deviceZone()
  const abroad = here && !sameClock(new Date(), here, timezone)
  return (
    <form className="panel stack" onSubmit={(event) => { event.preventDefault(); save({ timezone, grace_minutes, cache_gb }) }}>
      <h2>{t('Time and space')}</h2>
      <div className="side-by-side" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))' }}>
        <Field label={t('Time zone')} help={abroad ? t('This device is set to {zone}', { zone: zoneName(here) }) : undefined}>{(id) => <select id={id} className="input" value={timezone} onChange={(e) => set({ timezone: e.target.value })}>{!zones.includes(timezone) && <option>{timezone}</option>}{zones.map((zone) => <option key={zone}>{zone}</option>)}</select>}</Field>
        <Field label={t('Publish late posts up to')} help={t('If the computer was off, older posts are marked as missed.')}>
          {(id) => <select id={id} className="input" value={grace_minutes} onChange={(e) => set({ grace_minutes: Number(e.target.value) })}>{[...new Set([15, 60, 180, 720, 1440, grace_minutes])].sort((a, b) => a - b).map((value) => <option key={value} value={value}>{value < 60 ? t('{count} minutes late', { count: value }) : value === 60 ? t('1 hour late') : t('{count} hours late', { count: decimal(value / 60) })}</option>)}</select>}
        </Field>
        <Field label={t('Space for converted files')} help={t('The oldest are deleted first. Your originals stay.')}>{(id) => <select id={id} className="input" value={cache_gb} onChange={(e) => set({ cache_gb: Number(e.target.value) })}>{[...new Set([5, 10, 20, 50, 100, cache_gb])].sort((a, b) => a - b).map((value) => <option key={value} value={value}>{value} GB</option>)}</select>}</Field>
      </div>
      <button className="btn main-action" style={{ justifySelf: 'start' }}>{t('Save')}</button>
    </form>
  )
}

function About({ shared }: { shared: boolean }) {
  const { state } = useStore()
  const parts: [Text, boolean | null | undefined, Text, Text][] = [
    ['Browser', state.browser, 'Ready', 'Missing: accounts that need a browser will not work'],
    ['Browser sandbox', state.sandbox, 'On', state.sandbox === false ? 'Off: start the container with the supplied seccomp file' : 'Known after the first window'],
    ['Video conversion', state.ffmpeg, 'Ready', 'Missing'],
    ['Phone tools', state.adb, 'Ready', 'Missing'],
  ]
  if (shared) parts.push(['Windows for managers', state.locked, 'Ready', 'Off: only an owner can open windows, because Castwerk does not run in its container'])
  return (
    <section className="panel stack">
      <h2>Castwerk {state.version}</h2>
      <ul className="stack tight">{parts.map(([name, ok, good, bad]) => <li key={name} className="row"><span className={`dot ${ok ? '' : ok === null ? 'warn' : 'bad'}`} /><b>{t(name)}</b><span className="muted small">{t(ok ? good : bad)}</span></li>)}</ul>
    </section>
  )
}
