import { useState, type FormEvent } from 'react'
import { post } from '../api'
import { t } from '../language'
import { deviceZone } from '../time'
import { Field } from '../ui'
import { howToSignIn, Restore, restored } from './Backup'

type Twice = { password: string; again: string }
export const differs = ({ password, again }: Twice) => password !== again

export const NewPassword = ({ value, onChange }: { value: Twice; onChange: (value: Twice) => void }) => (
  <>
    <Field label={t('Password')} help={t('At least 10 characters')}>
      {(id) => <input id={id} className="input" type="password" autoFocus required minLength={10} autoComplete="new-password" value={value.password} onChange={(e) => onChange({ ...value, password: e.target.value })} />}
    </Field>
    <Field label={t('Repeat the password')}>
      {(id) => <input id={id} className="input" type="password" required autoComplete="new-password" value={value.again} onChange={(e) => onChange({ ...value, again: e.target.value })} />}
    </Field>
  </>
)

/** The first page, or with `names` the sign-in of an installation with several people. Whoever is alone only needs the password. */
export function Gate({ fresh, names, onDone }: { fresh: boolean; names: boolean; onDone: () => void }) {
  const [name, setName] = useState('')
  const [value, setValue] = useState({ password: '', again: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const [leaving, setLeaving] = useState(true) // an upload is not lost by a wrong click
  const back = restored.use((answer) => answer)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (fresh && differs(value)) return setError(t('The two passwords are different.'))
    setBusy(true)
    setError('')
    try {
      await post(fresh ? '/setup' : '/login', { password: value.password, timezone: deviceZone(), ...(names ? { name } : {}) })
      restored.set(null) // what it says is over with the first sign-in
      onDone()
    } catch (problem) {
      setError((problem as Error).message)
    }
    setBusy(false)
  }

  if (fresh && restoring) return (
    <main className="gate">
      <div className="panel">
        <img src="/icon.svg" alt="" width={48} height={48} />
        <h1>{t('Restore a backup')}</h1>
        <Restore fresh onStep={(step) => setLeaving(step === 'choose' || step === 'confirm')} onDone={onDone} />
        {leaving && <button type="button" className="btn quiet" onClick={() => setRestoring(false)}>{t('Start without a backup')}</button>}
      </div>
    </main>
  )
  return (
    <main className="gate">
      <form className="panel" onSubmit={submit}>
        <img src="/icon.svg" alt="" width={48} height={48} />
        <div className="stack tight">
          <h1>{fresh ? t('Welcome to Castwerk') : 'Castwerk'}</h1>
          {fresh && <p className="muted">{t('Choose a password for this web interface. It protects the accounts you sign in to here, so use a long one.')}</p>}
        </div>
        {!fresh && back && (
          <div className="note stack tight" role="status">
            <p>{howToSignIn(back)}</p>
            <p>{t('Castwerk is paused. Look through the planner before you end the pause.')}</p>
          </div>
        )}
        {names && !fresh && <Field label={t('Name')}>{(id) => <input id={id} className="input" autoFocus required maxLength={80} autoComplete="username" value={name} onChange={(e) => setName(e.target.value)} />}</Field>}
        {fresh ? <NewPassword value={value} onChange={setValue} /> : (
          <Field label={t('Password')} help={names ? t('Forgotten? The owner of this Castwerk can give you a new link.') : undefined}>
            {(id) => <input id={id} className="input" type="password" autoFocus={!names} required autoComplete="current-password" value={value.password} onChange={(e) => setValue({ ...value, password: e.target.value })} />}
          </Field>
        )}
        {error && <p className="note bad" role="alert">{error}</p>}
        <button className="btn main-action" disabled={busy}>{fresh ? t('Create password') : t('Sign in')}</button>
        {fresh && <button type="button" className="btn quiet" onClick={() => { setLeaving(true); setRestoring(true) }}>{t('I have a backup')}</button>}
      </form>
    </main>
  )
}
