import { useEffect, useId, useState } from 'react'

import { MockBadge } from '../components/MockBadge'
import {
  confirmMockCity,
  loadPendingCityQueue,
  MOCK_ASSIGNABLE_CITIES,
  type AdminCityRef,
  type PendingContract,
} from '../mocks/admin'
import { formatDate, formatNumber } from '../utils/format'

interface PendingRowProps {
  readonly contract: PendingContract
  readonly onAssigned: (contract: PendingContract, city: AdminCityRef) => void
}

function PendingRow({ contract, onAssigned }: PendingRowProps) {
  const selectId = useId()
  const [choice, setChoice] = useState(contract.suggestion?.city.id ?? '')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(false)

  async function assign() {
    setBusy(true)
    setProblem(false)
    try {
      const result = await confirmMockCity(contract.id, choice)
      onAssigned(contract, result.city)
    } catch {
      setProblem(true)
      setBusy(false)
    }
  }

  return (
    <tr>
      <td dir="ltr" className="table__code">
        {contract.contractNumber}
      </td>
      <td>
        {contract.suggestion === null ? (
          <span className="muted">لا يوجد اقتراح</span>
        ) : (
          contract.suggestion.city.nameAr
        )}
      </td>
      <td className="table__code">
        {contract.suggestion === null
          ? '—'
          : `${formatNumber(Math.round(contract.suggestion.confidence * 100))}٪`}
      </td>
      <td>{formatNumber(contract.pageCount)}</td>
      <td>{formatDate(contract.receivedAt)}</td>
      <td>
        <div className="row-actions">
          <label className="visually-hidden" htmlFor={selectId}>
            اختيار مدينة للعقد {contract.contractNumber}
          </label>
          <select
            id={selectId}
            className="select"
            value={choice}
            disabled={busy}
            onChange={(event) => {
              setChoice(event.target.value)
            }}
          >
            <option value="">اختر مدينة…</option>
            {MOCK_ASSIGNABLE_CITIES.map((city) => (
              <option key={city.id} value={city.id}>
                {city.nameAr}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="button"
            disabled={busy || choice === ''}
            onClick={() => void assign()}
          >
            تأكيد المدينة
          </button>
        </div>
        {problem && (
          <p className="problem" role="alert">
            تعذّر تأكيد المدينة.
          </p>
        )}
      </td>
    </tr>
  )
}

/** Contracts in UNASSIGNED with the system's suggestion, waiting for an administrator. */
export function PendingCityQueue() {
  const [queue, setQueue] = useState<PendingContract[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void loadPendingCityQueue().then((items) => {
      if (active) {
        setQueue(items)
      }
    })
    return () => {
      active = false
    }
  }, [])

  function handleAssigned(contract: PendingContract, city: AdminCityRef) {
    setQueue((current) => (current === null ? null : current.filter((item) => item.id !== contract.id)))
    setNotice(`تم تأكيد مدينة العقد ${contract.contractNumber}: ${city.nameAr} (بيانات تجريبية).`)
  }

  return (
    <section className="admin__panel" aria-labelledby="pending-title">
      <div className="panel__head">
        <h3 id="pending-title" className="admin__subtitle">
          العقود بانتظار تأكيد المدينة
        </h3>
        <MockBadge label="قائمة العقود بانتظار المدينة" />
      </div>
      <p className="muted">
        كل عقد جديد يبدأ في المدينة المحجوزة «غير مسندة». يؤكد المدير المدينة المقترحة أو يختار غيرها؛
        الاقتراح لا يمنح وصولًا بحد ذاته.
      </p>
      {notice !== null && (
        <p className="notice" role="status">
          {notice}
        </p>
      )}
      {queue === null && <p className="muted">جارٍ التحميل…</p>}
      {queue !== null && queue.length === 0 && (
        <p className="muted">لا توجد عقود بانتظار المدينة.</p>
      )}
      {queue !== null && queue.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">عقود بانتظار تأكيد المدينة</caption>
            <thead>
              <tr>
                <th scope="col">رقم العقد</th>
                <th scope="col">المدينة المقترحة</th>
                <th scope="col">الثقة</th>
                <th scope="col">الصفحات</th>
                <th scope="col">تاريخ الاستلام</th>
                <th scope="col">الإجراء</th>
              </tr>
            </thead>
            <tbody>
              {queue.map((contract) => (
                <PendingRow key={contract.id} contract={contract} onAssigned={handleAssigned} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
