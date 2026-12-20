import { useEffect, useId, useState, type SyntheticEvent } from 'react'

import { devLogin, fetchDevUsers, passwordLogin, type DevUser } from '../api/session'
import { Logo } from './Logo'

type Users = { state: 'loading' } | { state: 'unavailable' } | { state: 'ready'; users: DevUser[] }
type Problem = 'credentials' | 'failed' | 'limited' | 'notReady' | 'missing' | 'mustChange' | null

// One message for an unknown user and a wrong password: the screen never says which it was.
const PROBLEMS: Record<Exclude<Problem, null>, string> = {
  credentials: 'اسم المستخدم أو كلمة المرور غير صحيحة.',
  failed: 'تعذّر تسجيل الدخول.',
  limited: 'محاولات كثيرة. حاول مرة أخرى لاحقًا.',
  notReady: 'تسجيل الدخول بكلمة المرور غير متاح بعد في هذه البيئة.',
  missing: 'أدخل اسم المستخدم وكلمة المرور.',
  // Interim until the change-password screen of #37 lands: never continue into the application.
  mustChange: 'يجب تغيير كلمة المرور المؤقتة قبل المتابعة. تواصل مع مدير الإدارة.',
}

/** A synthetic development user kept for tests only, never offered in the picker. */
const HIDDEN_DEV_USERS: ReadonlySet<string> = new Set(['nocity'])

interface LoginScreenProps {
  onSignedIn: () => void
}

/**
 * Login (frame 01 of the Deraah design). The user name and the password go in a POST body to
 * /api/auth/login, never into the address or any storage. On a development server only, the
 * synthetic users of the development login (ADR-0012) are offered below the form, when the API
 * lists them.
 */
export function LoginScreen({ onSignedIn }: LoginScreenProps) {
  const userId = useId()
  const passwordId = useId()
  const problemId = useId()
  const [users, setUsers] = useState<Users>(
    import.meta.env.DEV ? { state: 'loading' } : { state: 'unavailable' },
  )
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem>(null)

  useEffect(() => {
    if (!import.meta.env.DEV) {
      return
    }
    const controller = new AbortController()
    let active = true
    void fetchDevUsers(controller.signal).then((result) => {
      if (active) {
        setUsers(
          result.kind === 'ok'
            ? {
                state: 'ready',
                users: result.data.filter((user) => !HIDDEN_DEV_USERS.has(user.username)),
              }
            : { state: 'unavailable' },
        )
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [])

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    const name = username.trim()
    if (name === '' || password === '') {
      setProblem('missing')
      return
    }
    setBusy(true)
    setProblem(null)
    const result = await passwordLogin(name, password)
    setBusy(false)
    setPassword('')
    switch (result.kind) {
      case 'ok':
        if (result.data.mustChangePassword) {
          setProblem('mustChange')
          return
        }
        onSignedIn()
        return
      case 'unauthorized':
      case 'invalid':
      case 'forbidden':
        setProblem('credentials')
        return
      case 'limited':
        setProblem('limited')
        return
      case 'notFound':
        setProblem('notReady')
        return
      default:
        setProblem('failed')
    }
  }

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

  return (
    <section className="login-card" aria-labelledby="login-title">
      <Logo size="md" />
      <h2 id="login-title" className="login-card__title">
        تسجيل الدخول
      </h2>
      <p className="muted">ادخل باسم المستخدم وكلمة المرور الخاصة بك.</p>
      <form className="login-card__form" noValidate onSubmit={(event) => void submit(event)}>
        <label className="form__label" htmlFor={userId}>
          اسم المستخدم
        </label>
        <input
          id={userId}
          className="form__input"
          dir="ltr"
          autoComplete="username"
          placeholder="مثال: m.ahmed"
          value={username}
          disabled={busy}
          aria-describedby={problem === null ? undefined : problemId}
          onChange={(event) => {
            setUsername(event.target.value)
          }}
        />
        <label className="form__label" htmlFor={passwordId}>
          كلمة المرور
        </label>
        <input
          id={passwordId}
          className="form__input"
          type="password"
          dir="ltr"
          autoComplete="current-password"
          value={password}
          disabled={busy}
          aria-describedby={problem === null ? undefined : problemId}
          onChange={(event) => {
            setPassword(event.target.value)
          }}
        />
        {problem !== null && (
          <p id={problemId} className="problem" role="alert">
            {PROBLEMS[problem]}
          </p>
        )}
        <button type="submit" className="button button--primary button--block" disabled={busy}>
          دخول
        </button>
      </form>
      <p className="muted login-card__help">نسيت كلمة المرور؟ تواصل مع مدير الإدارة.</p>

      {users.state === 'ready' && users.users.length > 0 && (
        <div className="login-card__dev">
          <p className="login__note">بيئة التطوير فقط: مستخدمون تجريبيون وبيانات غير حقيقية.</p>
          <ul className="login__users">
            {users.users.map((user) => (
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
        </div>
      )}
    </section>
  )
}
