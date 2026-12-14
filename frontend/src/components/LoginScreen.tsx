import { useEffect, useState } from 'react'

import { devLogin, fetchDevUsers, type DevUser } from '../api/session'

type Users = { state: 'loading' } | { state: 'unavailable' } | { state: 'ready'; users: DevUser[] }
type Problem = 'failed' | 'limited' | null

const PROBLEMS: Record<Exclude<Problem, null>, string> = {
  failed: 'تعذّر تسجيل الدخول.',
  limited: 'محاولات كثيرة. حاول مرة أخرى لاحقًا.',
}

interface LoginScreenProps {
  onSignedIn: () => void
}

/**
 * Development login (ADR-0012): pick one of the synthetic users. The list comes from the API and
 * exists only where the development login is switched on; anywhere else this screen says that
 * signing in is not available.
 */
export function LoginScreen({ onSignedIn }: LoginScreenProps) {
  const [users, setUsers] = useState<Users>({ state: 'loading' })
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem>(null)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchDevUsers(controller.signal).then((result) => {
      if (active) {
        setUsers(
          result.kind === 'ok' ? { state: 'ready', users: result.data } : { state: 'unavailable' },
        )
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [])

  async function signIn(username: string) {
    setBusy(true)
    setProblem(null)
    const result = await devLogin(username)
    setBusy(false)
    if (result.kind === 'ok') {
      onSignedIn()
    } else {
      setProblem(result.kind === 'limited' ? 'limited' : 'failed')
    }
  }

  return (
    <section className="panel login" aria-labelledby="login-title">
      <h2 id="login-title" className="panel__title">
        تسجيل الدخول
      </h2>
      {users.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
      {users.state === 'unavailable' && (
        <p className="muted">تسجيل الدخول غير متاح في هذه البيئة.</p>
      )}
      {users.state === 'ready' && (
        <>
          <p className="login__note">بيئة التطوير فقط: مستخدمون تجريبيون وبيانات غير حقيقية.</p>
          <ul className="login__users">
            {users.users.map((user) => (
              <li key={user.username}>
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => void signIn(user.username)}
                >
                  <bdi>{user.displayName}</bdi>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {problem !== null && (
        <p className="problem" role="alert">
          {PROBLEMS[problem]}
        </p>
      )}
    </section>
  )
}
