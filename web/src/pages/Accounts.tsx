import { useId, useState, type FormEvent } from 'react'
import { del, patch, post as send } from '../api'
import { t, type Text } from '../language'
import { BrowserScreen, PhoneForm, PhoneTag, usePhone } from '../Live'
import { useOpened } from '../opened'
import { useStore } from '../store'
import { showMoment } from '../time'
import type { Account, Brand, Method, Option, Options, Platform } from '../types'
import { Badge, Empty, Field, Icon, OptionFields, Sheet } from '../ui'
import { Checkup } from './Checkup'
import { usePeople } from './People'

const RISK = { low: ['Low risk', 'ok'], medium: ['Some risk', 'warn'], high: ['High risk', 'bad'] } as const
const METHOD: Record<Method, Text> = { browser: 'You sign in through a browser window', token: 'Official and free, with a key you create', phone: 'Through your Android phone' }

export function Accounts() {
  const store = useStore()
  const mine = store.brands.filter((brand) => store.may(brand.id, 'manager'))
  const windows = store.me.owner || !!store.state.locked // the same rule as in the server
  const useSheet = (allowed: (account: Account) => boolean) => useOpened<Account>(
    ({ id }) => {
      const account = store.account(id)
      return account && allowed(account) ? account : undefined
    },
    (opened) => allowed(opened) && t('“{name}” was removed or moved to another project.', { name: opened.label }),
  )
  const managed = (account: Account) => store.may(account.brand_id, 'manager')
  const [edited, edit] = useSheet(managed)
  const [shown, show] = useSheet((account) => windows && managed(account))
  const [called, call] = useSheet(() => store.me.owner)
  const [second, setSecond] = useState('') // which of the other sign-ins the window is for
  const open = async (account: Account, key = '') => {
    if (!(await store.act(() => send(`/accounts/${account.id}/window${forSignIn(key)}`)))) return
    setSecond(key)
    show(account)
  }
  return (
    <>
      <div className="top"><h1>{t('Accounts')}</h1>{mine.length > 0 && <AddAccount brands={mine} windows={windows} onSignIn={open} />}</div>
      {!store.accounts.length && <Empty title={t('No accounts yet')}><p>{mine.length ? t('Add as many as you like, also several of the same platform. Every account gets its own separate browser, so they never mix.') : t('A manager of your project connects them. Then you can write posts for them.')}</p></Empty>}
      {!windows && store.accounts.some((account) => store.may(account.brand_id, 'manager') && store.platform(account.platform)?.method === 'browser') && (
        <p className="note">{t('Only the owner can open the windows of accounts and sign in there, because this Castwerk does not run in its container.')}</p>
      )}
      {store.accounts.length > 0 && <Checkup />}
      {store.brands.map((brand) => {
        const accounts = store.accounts.filter((account) => account.brand_id === brand.id)
        if (!accounts.length) return null
        return (
          <section key={brand.id} className="stack">
            <h2 className="brandline"><span className="swatch" style={{ background: brand.color }} />{brand.name}</h2>
            {!mine.includes(brand) && <p className="small muted">{t('A manager of this project connects its accounts.')}</p>}
            <div className="grid">
              {accounts.map((account) => <AccountCard key={account.id} account={account} manager={mine.includes(brand)} onOpen={windows ? (key) => open(account, key) : undefined} onEdit={() => edit(account)} onPhone={store.me.owner ? () => call(account) : undefined} />)}
            </div>
          </section>
        )
      })}
      {edited && <EditSheet account={edited} brands={mine} onClose={() => edit()} />}
      {shown && <WindowSheet account={shown} signIn={second} onClose={() => show()} />}
      {called && <PhoneSheet account={called} onClose={() => call()} />}
    </>
  )
}

const forSignIn = (key: string) => (key ? `?sign_in=${key}` : '')

/** An editor sees the state of an account. `onOpen` and `onPhone` are missing for whoever may not do that. */
function AccountCard({ account, manager, onOpen, onEdit, onPhone }: { account: Account; manager: boolean; onOpen?: (key?: string) => void; onEdit: () => void; onPhone?: () => void }) {
  const store = useStore()
  const platform = store.platform(account.platform)
  const [busy, setBusy] = useState(false)
  const check = async () => {
    setBusy(true)
    let found: Account | undefined
    if (await store.act(async () => { found = await send<Account>(`/accounts/${account.id}/check`) })) store.say(found!.status_note || (found!.status === 'connected' ? t('{name} is connected', { name: account.label }) : t('{name} is not signed in', { name: account.label })), found!.status !== 'connected' || !!found!.status_note)
    setBusy(false)
  }
  const trust = () => store.act(() => send(`/accounts/${account.id}/check?signed_in=true`), t('Saved. Rehearse a post to be sure.'))
  const browser = platform?.method === 'browser'
  const connected = account.status === 'connected'
  return (
    <article className="panel acc">
      <div className="row">
        <Badge platform={platform} size={38} />
        <div className="grow"><h3 className="clip">{account.label}</h3><div className="small muted clip">{account.handle || platform?.name}</div></div>
        {account.checking ? <span className="tag">{t('Being checked')}</span> : account.busy ? <span className="tag air">{t('On air')}</span> : connected ? <span className="tag ok">{t('Connected')}</span> : <span className="tag warn">{browser ? t('Not signed in') : t('Not connected')}</span>}
      </div>
      {account.status_note && <p className={`note ${connected ? 'warn' : 'bad'}`}>{account.status_note}</p>}
      {manager && <div className="row wrap">
        {browser && onOpen && <button className={`btn small ${connected ? '' : 'main-action'}`} disabled={account.busy && !account.checking} onClick={() => onOpen()}><Icon name="window" size={16} />{connected || account.window ? t('Open window') : t('Sign in')}</button>}
        {browser && onOpen && platform!.sign_ins.map(({ key, label }) => <button key={key} className="btn small" disabled={account.busy && !account.checking} onClick={() => onOpen(key)}>{label}</button>)}
        {onPhone && platform?.types.some((type) => type.method === 'phone') && <button className={`btn small ${browser ? 'quiet' : ''}`} onClick={onPhone}><Icon name="phone" size={16} />{t('Phone')}</button>}
        {browser && onOpen && !connected && account.checked_at && <button className="btn small quiet" title={t('If the site shows you as signed in but Castwerk does not notice')} onClick={trust}>{t('I am signed in')}</button>}
        <button className="btn small quiet" disabled={busy || account.window} onClick={check}>{t('Check')}</button>
        <button className="btn small quiet" onClick={onEdit}>{t('Settings')}</button>
      </div>}
      {manager && !onPhone && platform?.method === 'phone' && !connected && <p className="small muted">{t('Posts to it go through an Android phone. The owner of this Castwerk connects one.')}</p>}
      {account.checked_at && <p className="small muted">{t('Checked {when}', { when: showMoment(account.checked_at, store.settings.timezone) })}</p>}
    </article>
  )
}

function WindowSheet({ account, signIn, onClose }: { account: Account; signIn: string; onClose: () => void }) {
  const store = useStore()
  const second = store.platform(account.platform)?.sign_ins.find(({ key }) => key === signIn)
  const [busy, setBusy] = useState(false)
  const finish = async () => {
    setBusy(true)
    let found: (Account & { signed_in?: boolean }) | undefined
    const ok = await store.act(async () => { found = await del<Account>(`/accounts/${account.id}/window${forSignIn(second?.key ?? '')}`) })
    setBusy(false)
    if (!ok) return
    if (second) store.say(found!.signed_in ? t('Saved. Rehearse a post to be sure.') : t('{name} is not signed in there yet', { name: account.label }), !found!.signed_in)
    else store.say(found!.status === 'connected' ? t('{name} is connected', { name: account.label }) : t('{name} is not signed in yet', { name: account.label }), found!.status !== 'connected')
    onClose()
  }
  return (
    <Sheet title={second ? `${account.label}: ${second.label}` : account.label} wide={1180} lead={<Badge platform={store.platform(account.platform)} size={28} />} onClose={onClose} footer={
      <>
        <span className="small muted grow" style={{ minWidth: 200 }}>{t('This is a real browser inside Castwerk. Sign in as usual, with your second factor. Castwerk stores the session, never your password.')}</span>
        <button className="btn main-action" disabled={busy} onClick={finish}>{busy ? t('Checking …') : t('Done, close the window')}</button>
      </>
    }>
      <BrowserScreen accountId={account.id} />
    </Sheet>
  )
}

function PhoneSheet({ account, onClose }: { account: Account; onClose: () => void }) {
  const store = useStore()
  const shared = usePeople()?.some((person) => person.projects[account.brand_id])
  return (
    <Sheet title={t('Phone of {name}', { name: account.label })} wide={560} onClose={onClose}>
      <p className="small muted">{t('The app on the phone posts with the account that is signed in there. For several accounts of one platform, connect a phone or emulator for each of them.')}</p>
      {shared && !store.brand(account.brand_id)?.phone && (
        <p className="small muted">{t('Others work in this project too. So it only uses the phone from the settings when you allow it under “Name and posting times”.')} <a href={`#/settings/${account.brand_id}`}>{t('Open the settings of the project')}</a></p>
      )}
      <PhoneForm accountId={account.id} onChange={() => store.reload('accounts')} />
    </Sheet>
  )
}

const MODE = (platform: Platform): Option => ({
  key: 'mode', label: t('How posts are sent'), kind: 'select', help: t('With “I press the button”, Castwerk tells you when it is time. One click fills in the post, and you send it.'), default: '', required: false, max_length: 0, min_items: 0, max_items: 0,
  choices: [
    { value: '', label: platform.default_mode === 'assist' ? t('Recommended for {name} (I press the button)', { name: platform.name }) : t('Recommended for {name} (automatic)', { name: platform.name }) },
    { value: 'auto', label: t('Automatic') }, { value: 'assist', label: t('I press the button') },
  ],
})
const clean = (options: Options): Options => Object.fromEntries(Object.entries(options).filter(([, value]) => value !== ''))

/** A limit of the account. The browser refuses everything but whole numbers, and an empty field means the usual limit. */
const Limit = ({ label, help, max, value, onChange }: { label: string; help: string; max: number; value: unknown; onChange: (value: number | '') => void }) => (
  <Field label={label} help={help}>
    {(field) => (
      <input
        id={field} className="input" type="number" inputMode="numeric" min={0} max={max} step={1} value={String(value ?? '')} onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
        onWheel={(e) => e.currentTarget.blur()} // scrolling the page must not change the number
      />
    )}
  </Field>
)

const ProjectField = ({ brands, value, onChange }: { brands: Brand[]; value: number; onChange: (brand: number) => void }) => (
  <Field label={t('Project')}>{(id) => <select id={id} className="input" value={value} onChange={(e) => onChange(Number(e.target.value))}>{brands.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}</Field>
)

function AddAccount({ brands, windows, onSignIn }: { brands: Brand[]; windows: boolean; onSignIn: (account: Account) => void }) {
  const [adding, setAdding] = useState(false)
  return (
    <>
      <button className="btn main-action" onClick={() => setAdding(true)}><Icon name="plus" />{t('Add account')}</button>
      {adding && <AddSheet brands={brands} windows={windows} onClose={() => setAdding(false)} onAdded={(account, platform) => { setAdding(false); if (platform.method === 'browser' && windows) onSignIn(account) }} />}
    </>
  )
}

function AddSheet({ brands, windows, onClose, onAdded }: { brands: Brand[]; windows: boolean; onClose: () => void; onAdded: (account: Account, platform: Platform) => void }) {
  const store = useStore()
  const [platform, setPlatform] = useState<Platform | null>(null)
  const [label, setLabel] = useState('')
  const [chosen, setChosen] = useState(brands[0].id)
  const brand = (brands.find(({ id }) => id === chosen) ?? brands[0]).id // the chosen one may be taken away meanwhile
  const [secrets, setSecrets] = useState<Options>({})
  const [options, setOptions] = useState<Options>({})
  const [busy, setBusy] = useState(false)

  if (!platform)
    return (
      <Sheet title={t('Add an account')} wide={720} onClose={onClose}>
        <div className="choose">{store.platforms.map((item) => <button key={item.key} onClick={() => setPlatform(item)}><Badge platform={item} size={30} />{item.name}</button>)}</div>
        <p className="small muted">{t('None of them costs money. Castwerk works with your own sign-in, or with a free official key where a platform offers one.')}</p>
      </Sheet>
    )

  const save = async () => {
    setBusy(true)
    let made: Account | undefined
    const ok = await store.act(async () => { made = await send<Account>('/accounts', { brand_id: brand, platform: platform.key, label, secrets, options: clean(options) }); await store.reload('accounts') })
    setBusy(false)
    if (ok && made) {
      if (made.status === 'needs_login') store.say(made.status_note || t('Saved, but the sign-in did not work'), true)
      onAdded(made, platform)
    }
  }
  const [risk, tone] = RISK[platform.risk]
  return (
    <Sheet title={t('Add {name}', { name: platform.name })} lead={<Badge platform={platform} size={30} />} onClose={onClose} footer={
      <>
        <button className="btn quiet" onClick={() => setPlatform(null)}>{t('Back')}</button>
        <button className="btn main-action" disabled={busy || !label.trim()} onClick={save}>{platform.method === 'browser' ? (windows ? t('Save and sign in') : t('Save')) : t('Save and check')}</button>
      </>
    }>
      <div className="stack tight"><div className="row wrap"><span className={`tag ${tone}`}>{t(risk)}</span><span className="small muted">{t(METHOD[platform.method])}</span></div><p className="small">{platform.risk_note}</p></div>
      <div className="side-by-side">
        <Field label={t('Name')} help={t('Only shown in Castwerk')} required>{(field) => <input id={field} className="input" autoFocus maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} placeholder={t('My {name}', { name: platform.name })} />}</Field>
        {(brands.length > 1 || brand !== chosen) && <ProjectField brands={brands} value={brand} onChange={setChosen} />}
      </div>
      {platform.setup_help && <p className="note pre">{platform.setup_help}</p>}
      <OptionFields options={platform.credentials} values={secrets} onChange={setSecrets} secret />
      <OptionFields options={platform.account_options} values={options} onChange={setOptions} />
      {platform.method === 'phone' && (store.me.owner ? <PhoneHint /> : <p className="note">{t('Posts to it go through an Android phone. The owner of this Castwerk connects one.')}</p>)}
    </Sheet>
  )
}

const PhoneHint = () => {
  const { phone } = usePhone()
  return <div className="row wrap"><PhoneTag phone={phone} />{phone && !phone.connected && <a className="small" href="#/settings">{t('Connect a phone in the settings')}</a>}</div>
}

function EditSheet({ account, brands, onClose }: { account: Account; brands: Brand[]; onClose: () => void }) {
  const store = useStore()
  const platform = store.platform(account.platform)!
  const [changed, setChanged] = useState<Partial<Account>>({}) // the rest follows what somebody else may change meanwhile
  const [secrets, setSecrets] = useState<Options>({})
  const { label, options } = { ...account, ...changed }
  const brand = brands.find(({ id }) => id === changed.brand_id)?.id ?? account.brand_id
  const change = (values: Partial<Account>) => setChanged({ ...changed, ...values })
  const setOptions = (options: Options) => change({ options })
  const form = useId()
  // Whoever is alone has planned them all, but some may be from somebody who is gone.
  const planned = brand !== account.brand_id && store.posts.some((post) => (store.state.names || !post.made_by)
    && post.targets.some((target) => target.account_id === account.id && (target.status === 'queued' || post.state === 'live')))
  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (await store.act(async () => { await patch(`/accounts/${account.id}`, { label, brand_id: brand, options: clean(options), secrets }); await store.reload('accounts') }, t('Saved'))) onClose()
  }
  const remove = async () => {
    if (confirm(t('Remove {name}? Its sign-in and its planned posts are deleted. Nothing is deleted on {platform}.', { name: account.label, platform: platform.name })) && (await store.act(() => del(`/accounts/${account.id}`), t('Account removed')))) onClose()
  }
  return (
    <Sheet title={account.label} lead={<Badge platform={platform} size={30} />} onClose={onClose} footer={
      <>
        <button className="btn quiet danger" style={{ marginRight: 'auto' }} onClick={remove}>{t('Remove')}</button>
        <button className="btn main-action" form={form} disabled={!label.trim()}>{t('Save')}</button>
      </>
    }>
      <form id={form} className="stack" style={{ gap: 16 }} onSubmit={save}>
        <div className="side-by-side">
          <Field label={t('Name')}>{(field) => <input id={field} className="input" maxLength={80} value={label} onChange={(e) => change({ label: e.target.value })} />}</Field>
          {brands.length > 1 && <ProjectField brands={brands} value={brand} onChange={(brand_id) => change({ brand_id })} />}
        </div>
        {planned && <p className="note">{t('Posts that are planned for this account stay in the old project. They only go out if whoever planned them is in the new one too.')}</p>}
        <OptionFields options={[MODE(platform)]} values={options} onChange={setOptions} />
        <div className="side-by-side">
          <Limit label={t('Most posts in 24 hours')} help={platform.daily_limit ? t('Empty: {usual}. 0 means no limit.', { usual: platform.daily_limit }) : t('Empty or 0 means no limit.')} max={1000} value={options.daily_limit} onChange={(value) => setOptions({ ...options, daily_limit: value })} />
          <Limit label={t('Minutes between two posts')} help={platform.min_gap_minutes ? t('Empty: {usual}. 0 means no pause.', { usual: platform.min_gap_minutes }) : t('Empty or 0 means no pause.')} max={10080} value={options.min_gap_minutes} onChange={(value) => setOptions({ ...options, min_gap_minutes: value })} />
        </div>
        <OptionFields options={platform.account_options} values={options} onChange={setOptions} />
        {platform.credentials.length > 0 && <p className="small muted">{t('Leave the fields below empty to keep what is stored.')}</p>}
        <OptionFields options={platform.credentials.map((option) => ({ ...option, required: false }))} values={secrets} onChange={setSecrets} secret />
        <div className="note stack tight"><span className={`tag ${RISK[platform.risk][1]}`} style={{ justifySelf: 'start' }}>{t(RISK[platform.risk][0])}</span><span className="small">{platform.risk_note}</span></div>
      </form>
    </Sheet>
  )
}
