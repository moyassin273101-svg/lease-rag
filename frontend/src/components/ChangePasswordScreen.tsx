import { useState, type SyntheticEvent } from 'react'

import { changePassword } from '../api/session'
import { Logo } from './Logo'

const MIN_LENGTH = 12
const MAX_LENGTH = 128

type Problem = 'current' | 'policy' | 'mismatch' | 'limited' | 'failed' | null

const PROBLEMS: Record<Exclude<Problem, null>, string> = {
  current: 'كلمة المرور الحالية غير صحيحة.',
  policy:
    'كلمة المرور الجديدة يجب أن تكون من 12 إلى 128 حرفًا، وأن تختلف عن الحالية وعن اسم المستخدم.',
  mismatch: 'كلمتا المرور الجديدتان غير متطابقتين.',
  limited: 'محاولات كثيرة. حاول مرة أخرى لاحقًا.',
  failed: 'تعذّر تغيير كلمة المرور.',
}

interface ChangePasswordScreenProps {
  /** True right after a login with a temporary password: nothing else is reachable. */
  required: boolean
  onChanged: () => void
  onSessionEnded: () => void
}

/**
 * Replace one's own password (P-18). The server checks the current password and the rules again
 * and ends every session of the user; this page keeps the new cookie it sets. The fields are
 * cleared after every attempt.
 */
export function ChangePasswordScreen({
  required,
  onChanged,
  onSessionEnded,
}: ChangePasswordScreenProps) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem>(null)
  const [done, setDone] = useState(false)

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    setProblem(null)
    if (next !== repeat) {
      setProblem('mismatch')
      return
    }
    if (next.length < MIN_LENGTH || next.length > MAX_LENGTH || next === current) {
      setProblem('policy')
      return
    }
    setBusy(true)
    const result = await changePassword(current, next)
    setBusy(false)
    setCurrent('')
    setNext('')
    setRepeat('')
    switch (result.kind) {
      case 'ok':
        setDone(true)
        onChanged()
        return
      case 'unauthorized':
        // Wrong current password. The session is still valid; the server counted a failure.
        setProblem('current')
        return
      case 'invalid':
        setProblem('policy')
        return
      case 'limited':
        setProblem('limited')
        return
      case 'notFound':
        onSessionEnded()
        return
      case 'forbidden':
        // No password to change (a development login): nothing to do here.
        setProblem('failed')
        return
      default:
        setProblem('failed')
    }
  }

  return (
    <section className="login-card" aria-labelledby="password-title">
      {required && <Logo size="md" />}
      <h2 id="password-title" className="login-card__title">
        تغيير كلمة المرور
      </h2>
      {required && <p className="login__note">كلمة المرور الحالية مؤقتة: غيّرها للمتابعة.</p>}
      {done ? (
        <p role="status">تم تغيير كلمة المرور.</p>
      ) : (
        <form className="login-card__form" onSubmit={(event) => void submit(event)}>
          <label className="field">
            <span className="form__label">كلمة المرور الحالية</span>
            <input
              className="form__input"
              type="password"
              autoComplete="current-password"
              dir="ltr"
              required
              maxLength={MAX_LENGTH}
              value={current}
              onChange={(event) => {
                setCurrent(event.target.value)
              }}
            />
          </label>
          <label className="field">
            <span className="form__label">كلمة المرور الجديدة</span>
            <input
              className="form__input"
              type="password"
              autoComplete="new-password"
              dir="ltr"
              required
              minLength={MIN_LENGTH}
              maxLength={MAX_LENGTH}
              value={next}
              onChange={(event) => {
                setNext(event.target.value)
              }}
            />
          </label>
          <label className="field">
            <span className="form__label">تأكيد كلمة المرور الجديدة</span>
            <input
              className="form__input"
              type="password"
              autoComplete="new-password"
              dir="ltr"
              required
              minLength={MIN_LENGTH}
              maxLength={MAX_LENGTH}
              value={repeat}
              onChange={(event) => {
                setRepeat(event.target.value)
              }}
            />
          </label>
          <p className="muted form__hint">12 حرفًا على الأقل، ولا تكون اسم المستخدم ولا الحالية.</p>
          <button type="submit" className="button button--primary button--block" disabled={busy}>
            حفظ
          </button>
        </form>
      )}
      {problem !== null && (
        <p className="problem" role="alert">
          {PROBLEMS[problem]}
        </p>
      )}
    </section>
  )
}
