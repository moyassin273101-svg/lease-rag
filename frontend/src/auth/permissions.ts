// Presentation-only helpers. The server decides on every request what a user may read or do;
// these functions only decide which menu items and screens are worth showing (CLAUDE.md rule 6:
// permission codes, never role names).
import type { Me } from '../api/session'

export const PERMISSION = {
  contractRead: 'contract:read',
  contractReadAll: 'contract:read_all',
  contractAssignCity: 'contract:assign_city',
  contractChangeCity: 'contract:change_city',
  contractConfirmTerms: 'contract:confirm_terms',
  /** P-23: the full contracts table of the administration. */
  contractReadDetails: 'contract:read_details',
  /** P-23: uploading contracts, and seeing one's own uploads. */
  contractUpload: 'contract:upload',
  userManage: 'user:manage',
  userManageCities: 'user:manage_cities',
  cityManage: 'city:manage',
} as const

export function hasAnyPermission(me: Me, codes: readonly string[]): boolean {
  return codes.some((code) => me.permissions.includes(code))
}

export function canReadContracts(me: Me): boolean {
  return hasAnyPermission(me, [PERMISSION.contractRead, PERMISSION.contractReadAll])
}

/** Search is a read over the user's own contracts; the server applies the same city scope. */
export function canSearch(me: Me): boolean {
  return canReadContracts(me)
}

export function canUseChat(me: Me): boolean {
  return canReadContracts(me)
}

/** P-23: the upload screen. The server checks `contract:upload` on every upload route. */
export function canUpload(me: Me): boolean {
  return hasAnyPermission(me, [PERMISSION.contractUpload])
}

/**
 * P-23 (OPEN-31): with `contract:assign_city` too, an uploader may upload into any active city
 * (the list of GET /api/cities); otherwise only into the cities of /me. Presentation only: the
 * server decides where an upload may go.
 */
export function uploadsIntoAnyCity(me: Me): boolean {
  return canUpload(me) && hasAnyPermission(me, [PERMISSION.contractAssignCity])
}

export interface AdminTab {
  readonly path: string
  readonly label: string
  readonly permissions: readonly string[]
}

export const ADMIN_TABS: readonly AdminTab[] = [
  {
    path: '/admin/pending',
    label: 'العقود بانتظار المدينة',
    permissions: [PERMISSION.contractAssignCity],
  },
  {
    path: '/admin/uploads',
    label: 'الملفات المرفوعة',
    permissions: [PERMISSION.contractAssignCity],
  },
  {
    path: '/admin/attention',
    label: 'بحاجة إلى متابعة',
    permissions: [PERMISSION.contractAssignCity],
  },
  {
    path: '/admin/terms',
    label: 'تأكيد التواريخ والأجرة',
    permissions: [PERMISSION.contractConfirmTerms],
  },
  { path: '/admin/cities', label: 'المدن', permissions: [PERMISSION.cityManage] },
  {
    path: '/admin/users',
    label: 'المستخدمون',
    permissions: [PERMISSION.userManage, PERMISSION.userManageCities],
  },
  // Last, so `/admin` keeps opening the queue it opened before P-23.
  {
    path: '/admin/contracts',
    label: 'كل العقود',
    permissions: [PERMISSION.contractReadDetails],
  },
]

export function allowedAdminTabs(me: Me): AdminTab[] {
  return ADMIN_TABS.filter((tab) => hasAnyPermission(me, tab.permissions))
}

export function canManageAdmin(me: Me): boolean {
  return allowedAdminTabs(me).length > 0
}
