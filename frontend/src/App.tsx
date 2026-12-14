import { useCallback, useEffect, useState } from 'react'

import { fetchMe, type Me } from './api/session'
import { Account } from './components/Account'
import { ChatArea } from './components/ChatArea'
import { ContractsList } from './components/ContractsList'
import { Header } from './components/Header'
import { LoginScreen } from './components/LoginScreen'

type Session =
  | { state: 'loading' }
  | { state: 'anonymous' }
  | { state: 'error' }
  | { state: 'signed-in'; me: Me }

export function App() {
  const [session, setSession] = useState<Session>({ state: 'loading' })
  // Raised after a login to ask the server again who is signed in.
  const [check, setCheck] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchMe(controller.signal).then((result) => {
      if (!active) {
        return
      }
      if (result.kind === 'ok') {
        setSession({ state: 'signed-in', me: result.data })
      } else if (result.kind === 'unauthorized') {
        setSession({ state: 'anonymous' })
      } else {
        setSession({ state: 'error' })
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [check])

  const signedIn = useCallback(() => {
    setCheck((count) => count + 1)
  }, [])
  const signedOut = useCallback(() => {
    setSession({ state: 'anonymous' })
  }, [])

  return (
    <div className="shell">
      <Header />
      <main className="shell__main">
        {session.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
        {session.state === 'error' && (
          <p className="problem" role="alert">
            تعذّر الاتصال بالخادم.
          </p>
        )}
        {session.state === 'anonymous' && <LoginScreen onSignedIn={signedIn} />}
        {session.state === 'signed-in' && (
          <>
            <Account me={session.me} onSignedOut={signedOut} />
            <ContractsList onSessionEnded={signedOut} />
            <ChatArea />
          </>
        )}
      </main>
    </div>
  )
}
