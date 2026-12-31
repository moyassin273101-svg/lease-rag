import { formatDate } from '../utils/format'

/** The derived statuses (docs/design/bulk-import-design.md, 5.0), in the order they are offered. */
export const CONTRACT_STATUSES = ['active', 'not_started', 'expired', 'renewed'] as const
export type KnownStatus = (typeof CONTRACT_STATUSES)[number]

/** `not_started` without a date: the answer has no start date, or the start is not known. */
export const STATUS_LABELS: Readonly<Record<KnownStatus, string>> = {
  active: 'ساري',
  not_started: 'لم يبدأ بعد',
  expired: 'منتهي',
  renewed: 'منتهي — تم تجديده',
}

/** ساري green, منتهي red, منتهي — تم تجديده and a coming contract in the brand colour. */
const BADGES: Readonly<Record<KnownStatus, string>> = {
  active: 'badge badge--ok',
  not_started: 'badge badge--renewed',
  expired: 'badge badge--down',
  renewed: 'badge badge--renewed',
}

export const UNKNOWN_STATUS = 'حالة غير معروفة'

/** The archive flag (5.1): a hidden contract. «الأرشيف» names the tab of ended contracts only. */
export const HIDDEN_CONTRACT = 'عقد مخفي'

export function isKnownStatus(status: string): status is KnownStatus {
  return (CONTRACT_STATUSES as readonly string[]).includes(status)
}

/** The words for a status. A code this build does not know gets a neutral text, never the code. */
export function statusLabel(status: string, startsOn: string | null = null): string {
  if (!isKnownStatus(status)) {
    return UNKNOWN_STATUS
  }
  return status === 'not_started' && startsOn !== null ? `يبدأ في ${formatDate(startsOn)}` : STATUS_LABELS[status]
}

export function statusBadge(status: string): string {
  return isKnownStatus(status) ? BADGES[status] : 'badge'
}
