import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { del, get, post as send, put } from '../api'
import { t } from '../language'
import { Once } from '../Once'
import { useStore } from '../store'
import { showMoment, WEEKDAYS } from '../time'
import type { ApiKey, Brand, BrandSettings, Slot } from '../types'
import { Field, Icon, Switch } from '../ui'
import { GoingLive } from './GoingLive'

/** The settings of one project. `shared`: somebody else works in it, which only the owner gets to know. */
export function ProjectSettings({ brand, shared }: { brand: Brand; shared: boolean }) {
  const manager = useStore().may(brand.id, 'manager')
  return (
    <>
      {manager && <Basics brand={brand} shared={shared} />}
      <TextBlocks brand={brand} />
      {manager ? (
        <>
          <Messages brand={brand} />
          <GoingLive brand={brand.id} />
          <Keys brand={brand} />
        </>
      ) : <p className="small muted">{t('A manager of this project looks after its name, posting times, messages and the start of the stream.')}</p>}
    </>
  )
}

export const NameAndColor = ({ name, color, onChange, fresh }: { name: string; color: string; onChange: (change: { name?: string; color?: string }) => void; fresh?: boolean }) => (
  <div className="row" style={{ alignItems: 'end' }}>
    <div className="grow"><Field label={t('Name')}>{(id) => <input id={id} className="input" autoFocus={fresh} maxLength={80} value={name} onChange={(e) => onChange({ name: e.target.value })} />}</Field></div>
    <Field label={t('Color')}>{(id) => <input id={id} className="input" style={{ width: 62, padding: 4 }} type="color" value={color} onChange={(e) => onChange({ color: e.target.value })} />}</Field>
  </div>
)

function Basics({ brand, shared }: { brand: Brand; shared: boolean }) {
  const { act, accounts, brands, me, reload } = useStore()
  const [changed, setChanged] = useState<Partial<Brand>>({}) // the rest follows what somebody else may change meanwhile
  const [time, setTime] = useState('18:00')
  const { name, color, phone, slots } = { ...brand, ...changed }
  const used = accounts.some((account) => account.brand_id === brand.id)
  const change = (values: Partial<Brand>) => setChanged({ ...changed, ...values })
  const add = (days: number[]) => change({ slots: [...slots, ...days.filter((day) => !slots.some((slot) => slot.weekday === day && slot.time === time)).map((weekday): Slot => ({ weekday, time }))].sort((a, b) => a.time.localeCompare(b.time)) })

  const save = (event: FormEvent) => {
    event.preventDefault()
    act(async () => {
      await put(`/brands/${brand.id}`, { name, color, ...(changed.phone === undefined ? {} : { phone: !!phone }) })
      if (changed.slots) await put(`/brands/${brand.id}/slots`, { slots })
      await reload('brands')
      setChanged({})
    }, t('Saved'))
  }
  const remove = () => confirm(`${t('Delete the project {name}?', { name: brand.name })}\n\n${t('All its posts and drafts are deleted too. What is online stays online.')}`) && act(async () => { await del(`/brands/${brand.id}`); await reload('brands') })
  return (
    <form className="panel stack" onSubmit={save}>
      <h2>{t('Name and posting times')}</h2>
      <NameAndColor name={name} color={color} onChange={change} />
      <div className="stack">
        <div className="stack tight"><h3>{t('Posting times')}</h3><p className="small muted">{t('“Next free slot” plans your posts at these times.')}</p></div>
        <div className="row wrap">
          <input className="input" style={{ width: 'auto' }} type="time" aria-label={t('Time')} value={time} onChange={(e) => e.target.value && setTime(e.target.value)} />
          <button type="button" className="btn small" onClick={() => add([0, 1, 2, 3, 4, 5, 6])}>{t('Every day')}</button>
          <button type="button" className="btn small" onClick={() => add([0, 1, 2, 3, 4])}>{t('Monday to Friday')}</button>
          <button type="button" className="btn small" onClick={() => add([5, 6])}>{t('Weekend')}</button>
        </div>
        <div className="slots">
          {WEEKDAYS.map((day, index) => (
            <div key={day}>
              <span className="label">{t(day)}</span>
              {slots.filter((slot) => slot.weekday === index).map((slot) => <span key={slot.time} className="slot">{slot.time}<button type="button" className="btn quiet icon small" aria-label={t('Remove {day} {time}', { day: t(day), time: slot.time })} onClick={() => change({ slots: slots.filter((other) => other !== slot) })}><Icon name="close" size={14} /></button></span>)}
              <button type="button" className="btn quiet small" aria-label={t('Add {time} on {day}', { time, day: t(day) })} onClick={() => add([index])}><Icon name="plus" size={14} />{time}</button>
            </div>
          ))}
        </div>
      </div>
      {me.owner && shared && <Switch label={t('May use the phone from the settings')} help={t('Others work in this project. They could post with every account that is signed in on the phone.')} checked={!!phone} onChange={(on) => change({ phone: on ? 1 : 0 })} />}
      <div className="row wrap">
        <button className="btn main-action" disabled={!name.trim() || !Object.keys(changed).length}>{t('Save')}</button>
        {me.owner && brands.length > 1 && !used && <button type="button" className="btn quiet danger" onClick={remove}>{t('Delete the project')}</button>}
      </div>
      {me.owner && brands.length > 1 && used && <p className="small muted">{t('To delete this project, first remove its accounts or move them to another one.')}</p>}
    </form>
  )
}

function TextBlocks({ brand }: { brand: Brand }) {
  const { act, reload } = useStore()
  const [draft, setDraft] = useState({ name: '', text: '' })
  const add = (event: FormEvent) => {
    event.preventDefault()
    act(async () => { await send('/snippets', { brand_id: brand.id, ...draft }); await reload('brands'); setDraft({ name: '', text: '' }) })
  }
  return (
    <section className="panel stack">
      <h2>{t('Text blocks')}</h2>
      <p className="small muted">{t('Hashtags, links or a signature you need again and again. One click inserts them while writing.')}</p>
      {brand.snippets.map((item) => <div key={item.id} className="row"><b>{item.name}</b><span className="grow clip muted">{item.text}</span><button type="button" className="btn quiet icon small" aria-label={t('Delete {name}', { name: item.name })} onClick={() => act(() => del(`/snippets/${item.id}`))}><Icon name="trash" size={16} /></button></div>)}
      <form className="row wrap" onSubmit={add}>
        <input className="input" style={{ width: 150 }} required maxLength={80} placeholder={t('Name')} aria-label={t('Name of the text block')} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
        <input className="input grow" style={{ minWidth: 180 }} required placeholder="#streamer #live" aria-label={t('Text')} value={draft.text} onChange={(e) => setDraft({ ...draft, text: e.target.value })} />
        <button className="btn">{t('Add')}</button>
      </form>
    </section>
  )
}

function Messages({ brand }: { brand: Brand }) {
  const { act, onEvent } = useStore()
  const path = `/brands/${brand.id}/settings`
  const [stored, setStored] = useState<BrandSettings>()
  const [draft, setDraft] = useState<BrandSettings>({ notify_url: '', notify_on: 'problems', notify_by: '' })
  const take = (settings: BrandSettings) => { setStored(settings); setDraft(settings) }
  const typed = useRef(false) // asked again when the answer is there: it may take a moment, and somebody types meanwhile
  typed.current = !!stored && (draft.notify_url !== stored.notify_url || draft.notify_on !== stored.notify_on)
  const load = useCallback(() => void get<BrandSettings>(path).then((settings) => { if (!typed.current) take(settings) }, () => {}), [path])
  useEffect(load, [load])
  // The address goes with whoever has entered it, when they do not manage the project any more, and another manager can change it.
  useEffect(() => onEvent((event) => { if (event.kind === 'people' || event.kind === 'brands') load() }), [onEvent, load])
  const save = (event: FormEvent) => {
    event.preventDefault()
    // Only what was changed here. The address on this page may be an old one that somebody has replaced meanwhile.
    const { notify_url, notify_on } = draft
    act(async () => take(await put<BrandSettings>(path, { notify_on, ...(notify_url !== stored?.notify_url && { notify_url }) })), t('Saved'))
  }
  if (!stored) return null
  return (
    <form className="panel stack" onSubmit={save}>
      <h2>{t('Messages')}</h2>
      <p className="small muted">{t('Castwerk tells you when a post is ready for you or failed. Works with a Discord webhook, an ntfy topic such as https://ntfy.sh/your-secret-topic, or any address that takes a plain text message.')}</p>
      <div className="side-by-side">
        <Field label={t('Message address')}>{(id) => <input id={id} className="input" type="url" autoComplete="off" placeholder="https://" value={draft.notify_url} onChange={(e) => setDraft({ ...draft, notify_url: e.target.value })} />}</Field>
        <Field label={t('Tell me')}>{(id) => <select id={id} className="input" value={draft.notify_on} onChange={(e) => setDraft({ ...draft, notify_on: e.target.value as BrandSettings['notify_on'] })}><option value="problems">{t('When I am needed or something fails')}</option><option value="all">{t('About every post')}</option><option value="never">{t('Never')}</option></select>}</Field>
      </div>
      {stored.notify_by && <p className="small muted">{t('The messages go to an address that {name} has entered. If you enter another one, they go there instead.', { name: stored.notify_by })}</p>}
      <div className="row wrap"><button className="btn main-action">{t('Save')}</button>{(stored.notify_url || stored.notify_by) && <button type="button" className="btn" onClick={() => act(() => send(`${path}/test`), t('Test message sent'))}>{t('Send a test message')}</button>}</div>
    </form>
  )
}

function Keys({ brand }: { brand: Brand }) {
  const { act, onEvent, settings, state } = useStore()
  const [keys, setKeys] = useState<ApiKey[]>([])
  const [name, setName] = useState('')
  const [fresh, setFresh] = useState('')
  const load = useCallback(() => void get<ApiKey[]>('/keys').then(setKeys, () => {}), [])
  useEffect(load, [load])
  useEffect(() => onEvent((event) => { if (event.kind === 'keys') load() }), [onEvent, load])
  const add = (event: FormEvent) => {
    event.preventDefault()
    act(async () => { setFresh((await send<{ key: string }>('/keys', { name, brand_id: brand.id })).key); setName('') })
  }
  const remove = (key: ApiKey) => confirm(t('Delete the key {name}? Scripts that use it stop working.', { name: key.name })) && act(() => del(`/keys/${key.id}`), t('Key deleted'))
  const about = (key: ApiKey) => [
    key.brand_id === null && t('Works for all projects.'),
    key.scope === 'live' && t('Can only report that you are live.'),
    state.names && key.made_by && t('Made by {name}.', { name: key.made_by }),
    key.used_at ? t('Ends with {ending}, last used {when}', { ending: key.ending, when: showMoment(key.used_at, settings.timezone) }) : t('Ends with {ending}, never used', { ending: key.ending }),
  ].filter(Boolean).join(' ')
  return (
    <section className="panel stack">
      <h2>{t('API keys for scripts')}</h2>
      <p className="muted small">{t('With a key, your own scripts can upload files, plan posts and read their status, but only in this project. A key cannot open accounts or change settings. Examples are in docs/API.md of Castwerk.')}</p>
      {keys.filter((key) => key.brand_id === null || key.brand_id === brand.id).map((key) => (
        <div key={key.id} className="row">
          <div className="grow"><b>{key.name}</b><div className="small muted">{about(key)}</div></div>
          <button className="btn small quiet danger" onClick={() => remove(key)}>{t('Delete')}</button>
        </div>
      ))}
      <form className="row" onSubmit={add}>
        <input className="input grow" required maxLength={80} aria-label={t('Name of the key')} placeholder={t('What is it for? For example: stream script')} value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn">{t('Create key')}</button>
      </form>
      {fresh && <Once title={t('Your new key')} label={t('New key')} value={fresh} done={t('I saved it')} onClose={() => setFresh('')}><p>{t('Copy it now. Castwerk stores only a fingerprint of it and cannot show it again.')}</p></Once>}
    </section>
  )
}
