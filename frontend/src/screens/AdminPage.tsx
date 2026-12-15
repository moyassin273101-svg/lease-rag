import { NavLink, Navigate, Outlet } from 'react-router'

import type { Me } from '../api/session'
import { allowedAdminTabs } from '../auth/permissions'
import { NoPermission } from './Messages'

const tabClass = ({ isActive }: { isActive: boolean }): string =>
  isActive ? 'tabs__link tabs__link--active' : 'tabs__link'

/** Frame for the admin screens. The tabs shown follow the user's permissions. */
export function AdminPage({ me }: { me: Me }) {
  const tabs = allowedAdminTabs(me)

  return (
    <section className="panel admin" aria-labelledby="admin-title">
      <h2 id="admin-title" className="panel__title">
        الإدارة
      </h2>
      <nav className="tabs" aria-label="أقسام الإدارة">
        <ul className="tabs__list">
          {tabs.map((tab) => (
            <li key={tab.path}>
              <NavLink to={tab.path} className={tabClass}>
                {tab.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <Outlet />
    </section>
  )
}

/** `/admin` has no screen of its own: send the user to the first tab they may open. */
export function AdminIndex({ me }: { me: Me }) {
  const first = allowedAdminTabs(me)[0]
  if (first === undefined) {
    return <NoPermission />
  }
  return <Navigate to={first.path} replace />
}
