import { useEffect, useState } from 'react'

import { MockBadge } from '../components/MockBadge'
import { loadAdminUsers, type AdminUser } from '../mocks/admin'

/** Users with the cities granted to them. Granting and revoking cities need `user:manage_cities`. */
export function UsersScreen() {
  const [users, setUsers] = useState<AdminUser[] | null>(null)

  useEffect(() => {
    let active = true
    void loadAdminUsers().then((items) => {
      if (active) {
        setUsers(items)
      }
    })
    return () => {
      active = false
    }
  }, [])

  return (
    <section className="admin__panel" aria-labelledby="users-title">
      <div className="panel__head">
        <h3 id="users-title" className="admin__subtitle">
          المستخدمون
        </h3>
        <MockBadge label="قائمة المستخدمين" />
      </div>
      <p className="muted">تظهر المدن المسندة إلى كل مستخدم؛ لا يمنح الدور وحده رؤية أي عقد.</p>
      {users === null && <p className="muted">جارٍ التحميل…</p>}
      {users !== null && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">المستخدمون والمدن المسندة إليهم</caption>
            <thead>
              <tr>
                <th scope="col">المستخدم</th>
                <th scope="col">الحالة</th>
                <th scope="col">المدن</th>
                <th scope="col">الأدوار</th>
              </tr>
            </thead>
            <tbody>
              {users.map((user) => (
                <tr key={user.id}>
                  <td>
                    <bdi>{user.displayName}</bdi>
                    <span className="table__secondary" dir="ltr">
                      {user.username}
                    </span>
                  </td>
                  <td>
                    {user.isActive ? (
                      <span className="badge badge--ok">نشط</span>
                    ) : (
                      <span className="badge badge--down">غير نشط</span>
                    )}
                  </td>
                  <td>
                    {user.cities.length === 0 ? (
                      <span className="muted">لا توجد مدن</span>
                    ) : (
                      <ul className="inline-list" aria-label={`مدن ${user.displayName}`}>
                        {user.cities.map((city) => (
                          <li key={city.id} className="chip">
                            {city.nameAr}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                  <td>
                    <ul className="inline-list" aria-label={`أدوار ${user.displayName}`}>
                      {user.roles.map((role) => (
                        <li key={role} className="chip" dir="ltr">
                          {role}
                        </li>
                      ))}
                    </ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
