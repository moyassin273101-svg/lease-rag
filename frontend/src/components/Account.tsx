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
    <section className="account" aria-labelledby="account-title">
      <h2 id="account-title" className="account__name">
        <bdi>{me.displayName}</bdi>
      </h2>
      {/* Display only: the server decides what each request may read. */}
      {me.permissions.includes('contract:read_all') ? (
        <p className="chip chip--city account__all-cities">كل المدن</p>
      ) : me.cities.length === 0 ? (
        <p className="muted">لا توجد مدن مسندة إليك.</p>
      ) : (
        <ul className="account__cities" aria-label="المدن المسندة إليك">
          {me.cities.map((city) => (
            <li key={city.id} className="chip chip--city">
              {city.nameAr}
            </li>
          ))}
        </ul>
      )}
      {!me.mustChangePassword && (
        <Link className="account__link" to="/account/password">
          تغيير كلمة المرور
        </Link>
      )}
      <button
        type="button"
        className="button button--outline"
        disabled={busy}
        onClick={() => void signOut()}
      >
        تسجيل الخروج
      </button>
    </section>
  )
}
