import '@fontsource-variable/bricolage-grotesque'
import '@fontsource-variable/schibsted-grotesk'
import './app.css'
import { StrictMode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { get, whenSignedOut } from './api'
import { settle } from './installation'
import { setLanguage, t } from './language'
import { go, useRoute } from './route'
import { Shell } from './Shell'
import { StoreProvider } from './store'
import { setTheme, theme } from './theme'
import type { State } from './types'
import { Gate } from './pages/Gate'
import { Join } from './pages/Join'

function Root() {
  const [state, setState] = useState<State | null>(null)
  const [error, setError] = useState('')
  const { page, id } = useRoute()
  const joining = page === 'join' && !!id
  const show = useCallback((found: State) => {
    if (found.signed_in && !settle(found.installation, found.me?.id)) return // the page starts anew
    setLanguage(found.language)
    setState(found)
    setError('')
  }, [])
  const load = useCallback(() => { get<State>('/state').then(show, (problem) => setError(problem.message)) }, [show])
  useEffect(() => {
    whenSignedOut(() => {
      setState((old) => old && { ...old, signed_in: false, me: undefined })
      get<State>('/state').then(show, () => {}) // somebody may have joined since, then the sign-in has to ask for a name
    })
  }, [show])
  useEffect(load, [load, joining]) // who is signed in may have another name by the time somebody opens a link
  const signedOut = () => {
    setState(null)
    go('plan')
    load()
  }
  const joined = () => {
    setState(null)
    location.replace('#/plan') // the link works only once, so it does not stay in the history
    load()
  }

  if (error) return <div className="gate"><div className="panel"><h1>{t('No connection')}</h1><p>{error}</p><button className="btn" onClick={load}>{t('Try again')}</button></div></div>
  if (!state) return <div className="gate" />
  if (joining && !state.setup) return <Join key={id} token={id} me={state.me} onDone={joined} onSignedOut={load} />
  if (!state.signed_in) return <Gate fresh={state.setup} names={state.names} onDone={load} />
  return <StoreProvider waiting={<div className="gate" />}><Shell onSignedOut={signedOut} /></StoreProvider>
}

setTheme(theme())
setLanguage('')
createRoot(document.getElementById('root')!).render(<StrictMode><Root /></StrictMode>)
