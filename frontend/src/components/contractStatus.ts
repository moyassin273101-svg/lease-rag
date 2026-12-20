/** Arabic labels for contract status codes. An unknown code is shown as the server sent it. */
export const STATUS_LABELS: Readonly<Record<string, string>> = {
  active: 'ساري',
  expired: 'منتهي',
  renewed: 'منتهي — تم تجديده',
  archived: 'مؤرشف',
}
