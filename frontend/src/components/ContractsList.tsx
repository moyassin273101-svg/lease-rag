import { useEffect, useState } from 'react'
import { Link } from 'react-router'

import { fetchContracts, type Contract } from '../api/contracts'
import { formatNumber } from '../utils/format'
import { STATUS_LABELS } from './contractStatus'
import { ContractDate, ShowroomName } from './UnconfirmedDate'

type LoadState = 'loading' | 'ready' | 'error' | 'limited'

interface ContractsListProps {
  onSessionEnded: () => void
}

function Period({ contract }: { readonly contract: Contract }) {
  // Arabic dates with Arabic-Indic digits, separated by a Unicode en dash; an unconfirmed date
  // carries its mark.
  return (
    <>
      <ContractDate contract={contract} field="effective_from" /> –{' '}
      <ContractDate contract={contract} field="effective_to" />
    </>
  )
}

/**
 * The contracts the server returns for this user. The list is whatever the server sends: this
 * component filters nothing and shows no total (rbac-authorization.md, section 7).
 */
export function ContractsList({ onSessionEnded }: ContractsListProps) {
  const [contracts, setContracts] = useState<Contract[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [state, setState] = useState<LoadState>('loading')

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchContracts(null, controller.signal).then((result) => {
      if (!active) {
        return
      }
      if (result.kind === 'ok') {
        setContracts(result.data.items)
        setNextCursor(result.data.nextCursor)
        setState('ready')
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else {
        setState(result.kind === 'limited' ? 'limited' : 'error')
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [onSessionEnded])

  async function loadMore() {
    if (nextCursor === null) {
      return
    }
    setState('loading')
    const result = await fetchContracts(nextCursor)
    if (result.kind === 'ok') {
      setContracts((shown) => [...shown, ...result.data.items])
      setNextCursor(result.data.nextCursor)
      setState('ready')
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setState(result.kind === 'limited' ? 'limited' : 'error')
    }
  }

  return (
    <section
      className="panel contracts"
      aria-labelledby="contracts-title"
      aria-busy={state === 'loading'}
    >
      <h2 id="contracts-title" className="panel__title">
        العقود
      </h2>
      <p className="visually-hidden" role="status">
        {state === 'ready' ? `عدد العقود المعروضة: ${formatNumber(contracts.length)}` : ''}
      </p>
      {state === 'ready' && contracts.length === 0 && (
        <p className="muted">لا توجد عقود متاحة لك.</p>
      )}
      {contracts.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">رقم العقد</th>
              <th scope="col">المدينة</th>
              <th scope="col">المعرض</th>
              <th scope="col">الحالة</th>
              <th scope="col">المدة</th>
            </tr>
          </thead>
          <tbody>
            {contracts.map((contract) => (
              <tr key={contract.id}>
                <td dir="ltr" className="table__code">
                  <Link to={`/contracts/${contract.id}`} dir="ltr">{contract.contractNumber}</Link>
                </td>
                <td>{contract.city.nameAr}</td>
                <td><ShowroomName contract={contract} /></td>
                <td>{STATUS_LABELS[contract.status] ?? contract.status}</td>
                <td className="table__code"><Period contract={contract} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {state === 'loading' && <p className="muted">جارٍ التحميل…</p>}

      {state === 'error' && (
        <p className="problem" role="alert">
          تعذّر تحميل العقود.
        </p>
      )}
      {state === 'limited' && (
        <p className="problem" role="alert">
          طلبات كثيرة. حاول مرة أخرى بعد قليل.
        </p>
      )}
      {state === 'ready' && nextCursor !== null && (
        <button type="button" className="button" onClick={() => void loadMore()}>
          عرض المزيد
        </button>
      )}
    </section>
  )
}
