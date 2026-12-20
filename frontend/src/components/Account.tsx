import { useState } from 'react'
import { Link } from 'react-router'

import { logout, type Me } from '../api/session'

interface AccountProps {
  me: Me
  onSignedOut: () => void
}

/** Who is signed in, the cities granted to them, and the way out. */
export function Account({ me, onSignedOut }: AccountProps) {
  const [busy, setBusy] = useState(false)

  async function signOut() {
    setBusy(true)
    // Whatever the answer, this browser stops showing the session's data.
    await logout()
    onSignedOut()
  }

  return (
    <section className="panel account" aria-labelledby="account-title">
      <div className="account__row">
        <h2 id="account-title" className="panel__title">
          <bdi>{me.displayName}</bdi>
        </h2>
        <div className="account__actions">
          {!me.mustChangePassword && <Link to="/account/password">تغيير كلمة المرور</Link>}
          <button type="button" className="button" disabled={busy} onClick={() => void signOut()}>
            تسجيل الخروج
          </button>
        </div>
      </div>
      {me.cities.length === 0 ? (
        <p className="muted">لا توجد مدن مسندة إليك.</p>
      ) : (
        <ul className="account__cities" aria-label="المدن المسندة إليك">
          {me.cities.map((city) => (
            <li key={city.id} className="chip">
              {city.nameAr}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
