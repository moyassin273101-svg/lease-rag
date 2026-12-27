import { NavLink } from 'react-router'

import { canManageAdmin, canReadContracts, canSearch, canUpload, canUseChat } from '../auth/permissions'
import type { Me } from '../api/session'

const linkClass = ({ isActive }: { isActive: boolean }): string =>
  isActive ? 'nav__link nav__link--active' : 'nav__link'

/**
 * The main menu. Only the items the user's permissions suggest are shown; this is a
 * presentation decision and not an access control (the server decides on every request).
 */
export function MainNav({ me }: { me: Me }) {
  return (
    <nav className="nav" aria-label="التنقل الرئيسي">
      <ul className="nav__list">
        {canReadContracts(me) && (
          <li>
            <NavLink to="/contracts" className={linkClass}>
              العقود
            </NavLink>
          </li>
        )}
        {canSearch(me) && (
          <li>
            <NavLink to="/search" className={linkClass}>
              البحث
            </NavLink>
          </li>
        )}
        {canUseChat(me) && (
          <li>
            <NavLink to="/chat" className={linkClass}>
              المحادثة
            </NavLink>
          </li>
        )}
        {canUpload(me) && (
          <li>
            <NavLink to="/uploads" className={linkClass}>
              رفع العقود
            </NavLink>
          </li>
        )}
        {canManageAdmin(me) && (
          <li>
            <NavLink to="/admin" className={linkClass}>
              الإدارة
            </NavLink>
          </li>
        )}
      </ul>
    </nav>
  )
}
