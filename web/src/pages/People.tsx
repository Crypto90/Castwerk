import { useEffect, useId, useState, type FormEvent } from 'react'
import { del, get, post as send, put } from '../api'
import { t, type Text } from '../language'
import { usePhone } from '../Live'
import { Once } from '../Once'
import { useOpened } from '../opened'
import { useStore } from '../store'
import { showMoment } from '../time'
import type { Person, Role } from '../types'
import { Field, Icon, Segmented, Sheet, Switch } from '../ui'

const README = 'https://github.com/Crypto90/Castwerk#open-it-from-other-devices'
const ONLY_HERE = ['localhost', '127.0.0.1', '[::1]']
const ROLES: Record<Role, Text> = { editor: 'Editor', manager: 'Manager' }

/** Everybody who may sign in here, for the owner. Nobody else can ask for this list. */
export function usePeople(): Person[] | undefined {
  const { state } = useStore() // comes anew whenever something about the people has changed
  const [people, setPeople] = useState<Person[]>()
  useEffect(() => { if (state.me?.owner) get<Person[]>('/people').then(setPeople, () => {}) }, [state])
  return people
}

export function People({ people }: { people: Person[] }) {
  const { act, me } = useStore()
  const { phone } = usePhone()
  const [inviting, setInviting] = useState(false)
  const [edited, edit] = useOpened<Person>((opened) => people.find(({ id }) => id === opened.id), ({ name }) => t('“{name}” was removed meanwhile.', { name }))
  const [link, setLink] = useState<{ name: string; token: string } | null>(null)
  const renew = (person: Person) => act(async () => {
    const { token } = await send<{ token: string }>(`/people/${person.id}/invite`)
    edit()
    setLink({ name: person.name, token })
  })
  const alone = people.length === 1
  return (
    <section className="panel stack">
      <div className="row wrap">
        <h2 className="grow">{t('People')}</h2>
        <button className="btn small" onClick={() => setInviting(true)}><Icon name="plus" size={16} />{t('Invite somebody')}</button>
      </div>
      {alone ? <p className="muted small">{t('Friends, family or your team can use Castwerk too. Everybody signs in with a password of their own and only sees the projects you choose.')}</p> : (
        <ul className="needs">
          {people.map((person) => (
            <li key={person.id}>
              <div className="grow">
                <div className="row wrap" style={{ gap: '2px 8px' }}><b>{person.name}</b>{person.id === me.id && <span className="tag">{t('You')}</span>}{person.owner && <span className="tag">{t('Owner')}</span>}</div>
                {!person.owner && <Projects person={person} />}
                <Seen person={person} />
              </div>
              {person.id !== me.id && (
                <>
                  {person.invited && <button className="btn small quiet" onClick={() => renew(person)}>{t('New link')}</button>}
                  <button className="btn small" aria-label={t('Edit {name}', { name: person.name })} onClick={() => edit(person)}>{t('Edit')}</button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {(inviting || edited) && <PersonSheet person={edited} people={people} phone={!!phone?.address} onClose={() => { setInviting(false); edit() }} onRenew={renew} onAdded={(name, token) => { setInviting(false); setLink({ name, token }) }} />}
      {link && <LinkSheet {...link} onClose={() => setLink(null)} />}
    </section>
  )
}

function Projects({ person }: { person: Person }) {
  const { brands } = useStore()
  const theirs = brands.filter((brand) => person.projects[brand.id])
  return <div className="small">{theirs.length ? theirs.map((brand) => `${brand.name}: ${t(ROLES[person.projects[brand.id]])}`).join(', ') : t('No project yet')}</div>
}

function Seen({ person }: { person: Person }) {
  const { settings } = useStore()
  return (
    <div className="small muted">
      {person.invited ? (person.link_open ? t('Invited, has not signed in yet') : t('Invited, but the link has expired'))
        : person.seen_at && t('Last sign-in: {when}', { when: showMoment(person.seen_at, settings.timezone) })}
    </div>
  )
}

function PersonSheet({ person, people, phone, onClose, onRenew, onAdded }: {
  person?: Person; people: Person[]; /** Whether there is a phone in the settings */ phone: boolean
  onClose: () => void; onRenew: (person: Person) => void; onAdded: (name: string, token: string) => void
}) {
  const { act, brands, me, reload, state } = useStore()
  const [changed, setChanged] = useState<{ name?: string; owner?: boolean }>({}) // the rest follows what another owner may change meanwhile
  const [chosen, setChosen] = useState<Record<string, Role | ''>>(!person && brands.length === 1 ? { [brands[0].id]: 'editor' } : {})
  const { name, owner } = { name: '', owner: false, ...person, ...changed }
  const roles = Object.fromEntries(brands.map(({ id }) => [id, chosen[id] ?? person?.projects[id]]).filter(([, role]) => role)) as Record<string, Role>
  const [mine, setMine] = useState(me.name)
  const [phones, setPhones] = useState<number[]>([]) // the projects that may go on using the phone from the settings
  const [busy, setBusy] = useState(false)
  const form = useId()

  const first = people.length === 1
  const opened = owner || !phone ? [] : brands.filter((brand) => roles[brand.id] && !brand.phone && !people.some((other) => other.projects[brand.id]))
  const wasManager = (id: number) => person?.owner || person?.projects[id] === 'manager'
  const losesKeys = person && !person.invited && !owner && brands.some((brand) => wasManager(brand.id) && roles[brand.id] !== 'manager')

  const save = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    let token = ''
    const ok = await act(async () => {
      if (first && mine.trim() !== me.name) await put('/me', { name: mine })
      const body = { name, owner, projects: owner ? {} : roles }
      if (person) await put(`/people/${person.id}`, body)
      else token = (await send<{ token: string }>('/people', body)).token
      for (const brand of opened.filter(({ id }) => phones.includes(id))) await put(`/brands/${brand.id}`, { name: brand.name, color: brand.color, phone: true })
      await reload('brands')
    }, person && t('Saved'))
    setBusy(false)
    if (token) onAdded(name.trim(), token)
    else if (ok) onClose()
  }
  const remove = async () => {
    const question = person!.invited ? t('Remove {name}? The link stops working.', { name: person!.name })
      : t('Remove {name}? They are signed out everywhere, and the keys they have made stop working, for example the script in OBS. Messages no longer go to an address they have entered. Their posts stay.', { name: person!.name })
    if (confirm(question) && (await act(() => del(`/people/${person!.id}`), t('{name} is removed', { name: person!.name })))) onClose()
  }
  return (
    <Sheet title={person ? person.name : t('Invite somebody')} wide={620} onClose={onClose} footer={
      <>
        {person && <button className="btn quiet danger" style={{ marginRight: 'auto' }} onClick={remove}>{t('Remove')}</button>}
        <button className="btn main-action" form={form} disabled={busy || !name.trim() || (first && !mine.trim())}>{person ? t('Save') : t('Create the link')}</button>
      </>
    }>
      <form id={form} className="stack" style={{ gap: 18 }} onSubmit={save}>
        <Field label={t('Name')} help={t('For signing in, together with a password they choose themselves.')}>{(id) => <input id={id} className="input" autoFocus={!person} autoComplete="off" maxLength={80} value={name} onChange={(e) => setChanged({ ...changed, name: e.target.value })} />}</Field>
        {first && <Field label={t('Your own name')} help={t('As soon as somebody else has signed in once, Castwerk asks you for your name too.')}>{(id) => <input id={id} className="input" autoComplete="off" maxLength={80} value={mine} onChange={(e) => setMine(e.target.value)} />}</Field>}
        {!owner && (
          <div className="stack">
            <div className="stack tight">
              <h3>{t('What may they do?')}</h3>
              <p className="small muted"><b>{t('Editor')}:</b> {t('writes and plans posts for the accounts that are connected.')}</p>
              <p className="small muted"><b>{t('Manager')}:</b> {t('also connects accounts, opens their windows and changes the settings of the project. Whoever sits in front of a window can use the whole account.')}</p>
              {!state.locked && <p className="small muted">{t('In this installation only an owner can open windows, because it does not run in the container of Castwerk.')}</p>}
            </div>
            {brands.map((brand) => (
              <div key={brand.id} className="stack tight">
                <div className="row wrap">
                  <span className="row grow" style={{ minWidth: 130 }}><span className="swatch" style={{ background: brand.color }} /><b className="clip">{brand.name}</b></span>
                  <Segmented label={brand.name} value={roles[brand.id] ?? ''} onChange={(role) => setChosen({ ...chosen, [brand.id]: role })} options={[['', t('No access')], ['editor', t('Editor')], ['manager', t('Manager')]]} />
                </div>
                {opened.includes(brand) && (
                  <div className="note stack tight">
                    <p>{t('From now on, somebody else works in this project. So its posts do not go out through the phone from the settings any more, unless you allow it.')}</p>
                    <Switch label={t('May use the phone from the settings')} checked={phones.includes(brand.id)} onChange={(on) => setPhones(on ? [...phones, brand.id] : phones.filter((id) => id !== brand.id))} />
                  </div>
                )}
              </div>
            ))}
            {!Object.keys(roles).length && <p className="note">{t('Without a project they can sign in, but see nothing yet.')}</p>}
          </div>
        )}
        <Switch label={t('Owner')} help={t('May do everything in every project, invite and remove people, and make a backup with all accounts in it.')} checked={owner} onChange={(owner) => setChanged({ ...changed, owner })} />
        {owner && <p className="note warn">{t('An owner can also remove you. Only choose this for somebody you trust with everything.')}</p>}
        {losesKeys && <p className="note warn">{t('The keys {name} has made where they are no manager any more stop working, for example the script in OBS. Messages of these projects no longer go to an address they have entered.', { name: person.name })}</p>}
        {person && !person.invited && (
          <div className="row wrap">
            <p className="grow small muted" style={{ minWidth: 200 }}>{t('Password forgotten? With a new link they choose another one. Until then the old one still works.')}</p>
            <button type="button" className="btn small" onClick={() => onRenew(person)}>{t('New link')}</button>
          </div>
        )}
      </form>
    </Sheet>
  )
}

const LinkSheet = ({ name, token, onClose }: { name: string; token: string; onClose: () => void }) => (
  <Once title={t('Link for {name}', { name })} label={t('Link')} value={`${location.origin}/#/join/${token}`} done={t('Done')} onClose={onClose}>
    <p>{t('Send this link to {name}, and to nobody else. It leads to a page where they choose their password.', { name })}</p>
    <p className="small muted">{t('It is valid for 7 days, works once and is only shown now. If it gets lost, make a new one.')}</p>
    {ONLY_HERE.includes(location.hostname) && (
      <p className="note warn">{t('This link only works on this computer, because you have opened Castwerk as {address}.', { address: location.hostname })} <a href={README} target="_blank" rel="noreferrer">{t('How to open Castwerk from other devices')}</a></p>
    )}
  </Once>
)
