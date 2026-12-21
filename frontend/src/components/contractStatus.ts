/** Arabic labels for contract status codes. An unknown code is shown as the server sent it. */
export const STATUS_LABELS: Readonly<Record<string, string>> = {
  active: 'ساري',
  expired: 'منتهي',
  renewed: 'منتهي — تم تجديده',
  archived: 'مؤرشف',
}

/** Badge classes per status: ساري green, منتهي red, منتهي — تم تجديده in the brand colour. */
export const STATUS_BADGES: Readonly<Record<string, string>> = {
  active: 'badge badge--ok',
  expired: 'badge badge--down',
  renewed: 'badge badge--renewed',
}
