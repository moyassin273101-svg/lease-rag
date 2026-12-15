import { useEffect, useId, useState } from 'react'

import { LoadStatus } from '../components/LoadStatus'
import { MockBadge } from '../components/MockBadge'
import {
  loadAdminPort,
  type AdminCityRef,
  type AdminPort,
  type PendingContract,
} from '../ports/admin'
import { usePortData } from '../ports/usePort'
import { formatDate, formatNumber } from '../utils/format'

interface QueueData {
  readonly port: AdminPort
  readonly queue: PendingContract[]
  readonly cities: AdminCityRef[]
}

async function readQueue(port: AdminPort): Promise<QueueData> {
  const [queue, cities] = await Promise.all([
    port.loadPendingCityQueue(),
    port.loadAssignableCities(),
  ])
  return { port, queue, cities }
}

interface PendingRowProps {
  readonly port: AdminPort
  readonly cities: readonly AdminCityRef[]
  readonly contract: PendingContract
  readonly onAssigned: (contract: PendingContract, city: AdminCityRef) => void
}

function PendingRow({ port, cities, contract, onAssigned }: PendingRowProps) {
  const selectId = useId()
  const [choice, setChoice] = useState(contract.suggestion?.city.id ?? '')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(false)

  async function assign() {
    setBusy(true)
    setProblem(false)
    try {
      const result = await port.confirmCity(contract.id, choice)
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
            {cities.map((city) => (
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
  const data = usePortData(loadAdminPort, readQueue)
  const [queue, setQueue] = useState<PendingContract[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    if (data.state === 'ready') {
      setQueue(data.data.queue)
    }
  }, [data])

  function handleAssigned(contract: PendingContract, city: AdminCityRef) {
    setQueue((current) => (current === null ? null : current.filter((item) => item.id !== contract.id)))
    setNotice(`تم تأكيد مدينة العقد ${contract.contractNumber}: ${city.nameAr} (بيانات تجريبية).`)
  }

  return (
    <section className="admin__panel" aria-labelledby="pending-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="pending-title" className="admin__subtitle">
          العقود بانتظار تأكيد المدينة
        </h3>
        {data.state !== 'unavailable' && <MockBadge label="قائمة العقود بانتظار المدينة" />}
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
      <LoadStatus data={data} what="قائمة العقود بانتظار المدينة" />
      {queue !== null && queue.length === 0 && (
        <p className="muted">لا توجد عقود بانتظار المدينة.</p>
      )}
      {queue !== null && queue.length > 0 && (
        <p className="visually-hidden" role="status">
          عدد العقود بانتظار المدينة: {formatNumber(queue.length)}
        </p>
      )}
      {data.state === 'ready' && queue !== null && queue.length > 0 && (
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
                <PendingRow
                  key={contract.id}
                  port={data.data.port}
                  cities={data.data.cities}
                  contract={contract}
                  onAssigned={handleAssigned}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
