// The result of a list, count or aggregate tool in a chat answer (P-19 `results` event, P-23F).
// Everything is rendered as React text nodes; contract numbers are links to the contract page.
import { Link } from 'react-router'

import type { ChatResult, RentOp, ResultRow } from '../ports/chat'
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

export function ChatResultView({ result }: { readonly result: ChatResult }) {
  return (
    <div className="chat-result">
      {result.tool === 'count_contracts' && (
        <p className="chat-result__figure">
          <span className="chat-result__value">{formatNumber(result.count)}</span>
          <span className="chat-result__label">عدد العقود المطابقة</span>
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
