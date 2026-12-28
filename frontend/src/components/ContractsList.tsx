import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router'

import { CONTRACTS_Q_MAX, fetchContracts, type Contract } from '../api/contracts'
import { formatNumber } from '../utils/format'
import { STATUS_LABELS } from './contractStatus'
import { ContractDate, ShowroomName } from './UnconfirmedDate'

type LoadState = 'loading' | 'ready' | 'error' | 'limited' | 'invalid'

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
 * component filters nothing and shows no total (rbac-authorization.md, section 7). The search
 * (P-23) is the server's too: `q` is sent, and the rows that come back are shown.
 */
export function ContractsList({ onSessionEnded }: ContractsListProps) {
  const [contracts, setContracts] = useState<Contract[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [state, setState] = useState<LoadState>('loading')
  const searchId = useId()
  const [text, setText] = useState('')
  // The applied search: trimmed text, or null for the whole list.
  const [applied, setApplied] = useState<{ readonly q: string | null }>({ q: null })
  const filter = applied.q === null ? {} : { q: applied.q }

  function search(event: SyntheticEvent) {
    event.preventDefault()
    const q = text.trim().slice(0, CONTRACTS_Q_MAX)
    setContracts([])
    setNextCursor(null)
    setState('loading')
    // A new object every time: the same text searched again reads the list again.
    setApplied({ q: q === '' ? null : q })
  }

  // Raised by every new listing and when the list is removed: the answer of an older listing,
  // a further page on its way included, is dropped.
  const round = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    round.current += 1
    void fetchContracts(null, controller.signal, applied.q === null ? {} : { q: applied.q }).then((result) => {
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
        setState(result.kind === 'limited' ? 'limited' : result.kind === 'invalid' ? 'invalid' : 'error')
      }
    })
    return () => {
      active = false
      round.current += 1
      controller.abort()
    }
  }, [onSessionEnded, applied])

  async function loadMore() {
    if (nextCursor === null) {
      return
    }
    const mine = round.current
    setState('loading')
    const result = await fetchContracts(nextCursor, undefined, filter)
    if (mine !== round.current) {
      return
    }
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
      <form className="filters" role="search" onSubmit={search}>
        <label className="field" htmlFor={searchId}>
          <span>رقم العقد أو اسم المعرض</span>
          <input
            id={searchId}
            className="form__input"
            type="search"
            autoComplete="off"
            maxLength={CONTRACTS_Q_MAX}
            value={text}
            onChange={(event) => {
              setText(event.target.value.slice(0, CONTRACTS_Q_MAX))
            }}
          />
        </label>
        <button type="submit" className="button">
          بحث في القائمة
        </button>
      </form>
      {state === 'ready' && contracts.length === 0 && (
        <p className="muted">{applied.q === null ? 'لا توجد عقود متاحة لك.' : 'لا توجد عقود مطابقة.'}</p>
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
      {state === 'invalid' && (
        <p className="problem" role="alert">
          عبارة البحث غير صالحة.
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
