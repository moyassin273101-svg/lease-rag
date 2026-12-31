// Arabic-Indic digits and Arabic month names, written out here so the rendering does not depend
// on the browser's locale data. Identifiers such as contract numbers stay as the server sent
// them and are rendered left-to-right at the call site.
const ARABIC_DIGITS = ['٠', '١', '٢', '٣', '٤', '٥', '٦', '٧', '٨', '٩'] as const

const ARABIC_MONTHS = [
  'يناير',
  'فبراير',
  'مارس',
  'أبريل',
  'مايو',
  'يونيو',
  'يوليو',
  'أغسطس',
  'سبتمبر',
  'أكتوبر',
  'نوفمبر',
  'ديسمبر',
] as const

/** Converts every Latin digit in `value` to its Arabic-Indic form. */
export function toArabicDigits(value: string | number): string {
  return String(value).replace(/[0-9]/g, (digit) => ARABIC_DIGITS[Number(digit)] ?? digit)
}

/** A whole number for display in Arabic, without grouping separators. */
export function formatNumber(value: number): string {
  return toArabicDigits(value)
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/

/**
 * An ISO date (`YYYY-MM-DD`) as an Arabic date, e.g. `٢٠٢٤-٠١-٣١` becomes
 * `٣١ يناير ٢٠٢٤`. Anything else is shown unchanged instead of guessed at.
 */
export function formatDate(iso: string | null): string {
  if (iso === null) {
    return '—'
  }
  const match = ISO_DATE.exec(iso)
  if (match === null) {
    return iso
  }
  const [, yearPart, monthPart, dayPart] = match
  if (yearPart === undefined || monthPart === undefined || dayPart === undefined) {
    return iso
  }
  const month = Number(monthPart)
  const monthName = ARABIC_MONTHS[month - 1]
  if (monthName === undefined) {
    return iso
  }
  return `${toArabicDigits(Number(dayPart))} ${monthName} ${toArabicDigits(yearPart)}`
}

/**
 * The calendar day of an ISO timestamp as an Arabic date, in the reader's own time zone: an
 * answer given after midnight carries the day the reader saw. An unreadable value → `—`.
 */
export function formatDay(timestamp: string): string {
  const at = new Date(timestamp)
  if (Number.isNaN(at.getTime())) {
    return '—'
  }
  const two = (value: number) => String(value).padStart(2, '0')
  return formatDate(
    `${String(at.getFullYear()).padStart(4, '0')}-${two(at.getMonth() + 1)}-${two(at.getDate())}`,
  )
}

/**
 * An amount in riyals, with Arabic-Indic digits, the Arabic thousands separator (٬) and at most
 * two decimals (٫), e.g. 48000 → `٤٨٬٠٠٠ ريال`, 1234.5 → `١٬٢٣٤٫٥ ريال`. Null → `—`.
 */
export function formatRiyal(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return '—'
  }
  const [whole = '0', fraction = ''] = (Math.round(value * 100) / 100).toFixed(2).split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, '٬')
  const decimals = fraction.replace(/0+$/, '')
  return `${toArabicDigits(grouped)}${decimals === '' ? '' : `٫${toArabicDigits(decimals)}`} ريال`
}
