import { useEffect, useState, type FormEvent } from 'react'
import { post } from '../api'
import { t } from '../language'
import { go } from '../route'
import type { Me } from '../types'
import { Field } from '../ui'
import { differs, NewPassword } from './Gate'

/** Where the link of an invitation leads. `me` is somebody who is signed in on this device already. */
export function Join({ token, me, onDone, onSignedOut }: { token: string; me?: Me; onDone: () => void; onSignedOut: () => void }) {
  const [name, setName] = useState('')
  const [value, setValue] = useState({ password: '', again: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { post<{ name: string }>('/join', { token }).then((found) => setName(found.name), (problem) => setError(problem.message)) }, [token])

  const work = async (job: () => Promise<unknown>, done: () => void) => {
    setBusy(true)
    setError('')
    try {
      await job()
      done()
    } catch (problem) {
      setError((problem as Error).message)
    }
    setBusy(false)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (differs(value)) return setError(t('The two passwords are different.'))
    work(() => post('/join', { token, password: value.password }), onDone)
  }
  const other = me && me.name !== name
  return (
    <main className="gate">
      <form className="panel" onSubmit={submit}>
        <img src="/icon.svg" alt="" width={48} height={48} />
        {!name ? <h1>Castwerk</h1> : other ? (
          <div className="stack tight">
            <h1>{t('This link is for {name}', { name })}</h1>
            <p className="muted">{t('You are signed in as {name} on this device. To go on, sign out first.', { name: me.name })}</p>
          </div>
        ) : (
          <div className="stack tight">
            <h1>{t('Hello {name}!', { name })}</h1>
            <p className="muted">{t('With Castwerk you plan posts for social media, together with others. Choose a password that only you know.')}</p>
          </div>
        )}
        {name && !other && (
          <>
            <Field label={t('Your name')} help={t('From now on you sign in with this name and your password.')}>{(id) => <input id={id} className="input" readOnly autoComplete="username" value={name} />}</Field>
            <NewPassword value={value} onChange={setValue} />
          </>
        )}
        {error && <p className="note bad" role="alert">{error}</p>}
        {name && (other ? <button type="button" className="btn main-action" disabled={busy} onClick={() => work(() => post('/logout'), onSignedOut)}>{t('Sign out')}</button>
          : <button className="btn main-action" disabled={busy}>{t('Create password')}</button>)}
        {(other || (error && !name)) && <button type="button" className="btn quiet" onClick={() => go('plan')}>{me ? t('Stay signed in as {name}', { name: me.name }) : t('To the sign-in page')}</button>}
      </form>
    </main>
  )
}
