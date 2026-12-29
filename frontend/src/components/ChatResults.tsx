// The result of a list, count or aggregate tool in a chat answer (P-19 `results` event, P-23F).
// Everything is rendered as React text nodes; contract numbers are links to the contract page.
import { Link } from 'react-router'

import type { AppliedFilters, ChatResult, RentOp, ResultRow } from '../ports/chat'
import { formatDate, formatNumber, formatRiyal } from '../utils/format'
import { STATUS_BADGES, STATUS_LABELS } from './contractStatus'

const OP_LABELS: Readonly<Record<RentOp, string>> = {
  min: 'أدنى إيجار سنوي',
  max: 'أعلى إيجار سنوي',
  avg: 'متوسط الإيجار السنوي',
  sum: 'مجموع الإيجار السنوي',
}

/** «١ عقد», «٢ عقدان»… kept simple: the number and «عقد/عقود». */
export function contractsLabel(count: number): string {
  return `${formatNumber(count)} ${count === 1 ? 'عقد' : 'عقود'}`
}

// The same words as the status badges of the table (one wording for contract status).
const FILTER_STATUS: Readonly<Record<NonNullable<AppliedFilters['status']>, string>> = {
  active: STATUS_LABELS['active'] ?? 'ساري',
  expired: STATUS_LABELS['expired'] ?? 'منتهي',
  renewed: STATUS_LABELS['renewed'] ?? 'منتهي — تم تجديده',
  any: 'الكل',
}

function hasText(value: string | undefined): value is string {
  return value !== undefined && value.trim() !== ''
}

/** The chips' text, exactly from the server's filters; dates as sent (ISO), rents in riyals. */
export function filterChips(filters: AppliedFilters): string[] {
  const statuses = filters.statuses ?? [filters.status ?? 'any']
  const chips = [`الحالة: ${statuses.map((status) => FILTER_STATUS[status]).join(' أو ')}`]
  for (const city of (filters.cities ?? []).filter(hasText)) {
    chips.push(`المدينة: ${city}`)
  }
  const dates: readonly [string | undefined, string][] = [
    [filters.startFrom, 'تبدأ من'],
    [filters.startTo, 'تبدأ حتى'],
    [filters.endFrom, 'تنتهي من'],
    [filters.endTo, 'تنتهي حتى'],
  ]
  for (const [value, label] of dates) {
    // Never a chip with a label and no value («تبدأ من» alone).
    if (hasText(value)) {
      chips.push(`${label} ${value.trim()}`)
    }
  }
  if (filters.rentMin !== undefined && Number.isFinite(filters.rentMin)) {
    chips.push(`الإيجار من ${formatRiyal(filters.rentMin)}`)
  }
  if (filters.rentMax !== undefined && Number.isFinite(filters.rentMax)) {
    chips.push(`الإيجار حتى ${formatRiyal(filters.rentMax)}`)
  }
  return chips
}

/** Read-only: the filters the server applied (F-135). Nothing here is sent back. */
function FilterChips({ filters }: { readonly filters: AppliedFilters }) {
  return (
    <ul className="filter-chips" aria-label="المرشحات المطبقة">
      {filterChips(filters).map((chip) => (
        <li key={chip} className="filter-chip">
          {chip}
        </li>
      ))}
    </ul>
  )
}

export function ChatResultView({ result }: { readonly result: ChatResult }) {
  return (
    <div className="chat-result">
      {result.filters !== null && <FilterChips filters={result.filters} />}
      {result.tool === 'count_contracts' && (
        <p className="chat-result__figure">
          <span className="chat-result__value">{formatNumber(result.count)}</span>
          <span className="chat-result__label">عدد العقود المطابقة</span>
        </p>
      )}
      {result.tool === 'count_contracts' && (result.byStatus?.length ?? 0) > 1 && (
        <p className="chat-result__parts">
          {(result.byStatus ?? [])
            .map(([status, count]) => `${FILTER_STATUS[status]}: ${formatNumber(count)}`)
            .join(' · ')}
        </p>
      )}
      {result.tool === 'aggregate_rent' && (
        <p className="chat-result__figure">
          <span className="chat-result__value">{formatRiyal(result.value)}</span>
          <span className="chat-result__label">
            {OP_LABELS[result.op]} — من {contractsLabel(result.contractsWithRent)} لها قيمة إيجار
          </span>
        </p>
      )}
      {result.rows.length > 0 && (
        <ResultTable
          rows={result.rows}
          total={result.tool === 'count_contracts' ? result.count : result.rows.length}
        />
      )}
      {result.tool === 'list_contracts' && result.rows.length === 0 && (
        <p className="muted">لا توجد عقود مطابقة.</p>
      )}
    </div>
  )
}

function ResultTable({ rows, total }: { readonly rows: readonly ResultRow[]; readonly total: number }) {
  const truncated = total > rows.length
  return (
    <div className="table-wrap" tabIndex={0} role="group" aria-label="جدول العقود">
      <table className="table table--compact">
        <caption className="table__caption">
          العقود المطابقة: {contractsLabel(total)}
          {truncated && <> — يُعرض أول {formatNumber(rows.length)}</>}
        </caption>
        <thead>
          <tr>
            <th scope="col">رقم العقد</th>
            <th scope="col">المدينة</th>
            <th scope="col">الحالة</th>
            <th scope="col">البداية</th>
            <th scope="col">النهاية</th>
            <th scope="col">الإيجار السنوي</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.ref}>
              <th scope="row">
                <Link to={`/contracts/${row.contractId}`}>
                  <bdi dir="ltr">{row.contractNumber}</bdi>
                </Link>
              </th>
              <td>{row.cityName}</td>
              <td>
                <span className={STATUS_BADGES[row.status]}>{STATUS_LABELS[row.status]}</span>
              </td>
              <td>{formatDate(row.startDate)}</td>
              <td>{formatDate(row.endDate)}</td>
              <td>{formatRiyal(row.annualRent)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
