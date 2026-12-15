import { LoadStatus } from '../components/LoadStatus'
import { MockBadge } from '../components/MockBadge'
import { loadAdminPort, type AdminPort } from '../ports/admin'
import { usePortData } from '../ports/usePort'
import { formatNumber } from '../utils/format'

const readUsers = (port: AdminPort) => port.loadAdminUsers()

/** Users with the cities granted to them. Granting and revoking cities need `user:manage_cities`. */
export function UsersScreen() {
  const data = usePortData(loadAdminPort, readUsers)
  const users = data.state === 'ready' ? data.data : null

  return (
    <section className="admin__panel" aria-labelledby="users-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="users-title" className="admin__subtitle">
          المستخدمون
        </h3>
        {data.state !== 'unavailable' && <MockBadge label="قائمة المستخدمين" />}
      </div>
      <p className="muted">تظهر المدن المسندة إلى كل مستخدم؛ لا يمنح الدور وحده رؤية أي عقد.</p>
      <LoadStatus data={data} what="قائمة المستخدمين" />
      {users !== null && users.length === 0 && <p className="muted">لا يوجد مستخدمون.</p>}
      {users !== null && users.length > 0 && (
        <p className="visually-hidden" role="status">
          عدد المستخدمين: {formatNumber(users.length)}
        </p>
      )}
      {users !== null && users.length > 0 && (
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
