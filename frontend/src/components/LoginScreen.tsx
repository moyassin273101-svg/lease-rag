import { useEffect, useState, type SyntheticEvent } from 'react'

import { devLogin, fetchDevUsers, passwordLogin, type DevUser } from '../api/session'

type Mode =
  | { state: 'loading' }
  | { state: 'unavailable' }
  | { state: 'password' }
  | { state: 'dev'; users: DevUser[] }
type Problem = 'failed' | 'limited' | null

const PROBLEMS: Record<Exclude<Problem, null>, string> = {
  failed: 'تعذّر تسجيل الدخول.',
  limited: 'محاولات كثيرة. حاول مرة أخرى لاحقًا.',
}

interface LoginScreenProps {
  onSignedIn: () => void
}

/**
 * The login. Where the development login is switched on, the API lists synthetic users to pick
 * (ADR-0012); where it is not (404), the interim username and password form (P-18). Every
 * refusal shows the same message: the screen never says whether the name exists.
 */
export function LoginScreen({ onSignedIn }: LoginScreenProps) {
  const [mode, setMode] = useState<Mode>({ state: 'loading' })
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchDevUsers(controller.signal).then((result) => {
      if (!active) {
        return
      }
      if (result.kind === 'ok') {
        setMode({ state: 'dev', users: result.data })
      } else if (result.kind === 'notFound') {
        setMode({ state: 'password' })
      } else {
        setMode({ state: 'unavailable' })
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [])

  async function signInAs(name: string) {
    setBusy(true)
    setProblem(null)
    const result = await devLogin(name)
    setBusy(false)
    if (result.kind === 'ok') {
      onSignedIn()
    } else {
      setProblem(result.kind === 'limited' ? 'limited' : 'failed')
    }
  }

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setProblem(null)
    const result = await passwordLogin(username.trim(), password)
    setBusy(false)
    // The password never stays in the page's memory longer than the request.
    setPassword('')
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
      {mode.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
      {mode.state === 'unavailable' && (
        <p className="muted">تسجيل الدخول غير متاح في هذه البيئة.</p>
      )}
      {mode.state === 'password' && (
        <form className="login__form" onSubmit={(event) => void submit(event)}>
          <p className="login__note">بيانات تجريبية غير حقيقية.</p>
          <label className="field">
            <span className="form__label">اسم المستخدم</span>
            <input
              className="form__input"
              name="username"
              autoComplete="username"
              dir="ltr"
              required
              maxLength={64}
              value={username}
              onChange={(event) => {
                setUsername(event.target.value)
              }}
            />
          </label>
          <label className="field">
            <span className="form__label">كلمة المرور</span>
            <input
              className="form__input"
              name="password"
              type="password"
              autoComplete="current-password"
              dir="ltr"
              required
              maxLength={128}
              value={password}
              onChange={(event) => {
                setPassword(event.target.value)
              }}
            />
          </label>
          <button type="submit" className="button" disabled={busy}>
            دخول
          </button>
        </form>
      )}
      {mode.state === 'dev' && (
        <>
          <p className="login__note">بيئة التطوير فقط: مستخدمون تجريبيون وبيانات غير حقيقية.</p>
          <ul className="login__users">
            {mode.users.map((user) => (
              <li key={user.username}>
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => void signInAs(user.username)}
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
