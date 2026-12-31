import { useCallback, useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router'

import { CONTRACTS_Q_MAX, fetchContracts, hasContracts, type Contract, type ContractView } from '../api/contracts'
import { formatNumber } from '../utils/format'
import { ContractStatus } from './ContractStatusBadge'
import { FoundElsewhere, panelId, tabId, useHasUpcoming, ViewTabs, type ViewProbe } from './ContractViews'
import { ContractDate, ONLY_END_UNKNOWN, ShowroomName } from './UnconfirmedDate'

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

const NOTHING: Readonly<Record<ContractView, string>> = {
  current: 'لا توجد عقود سارية متاحة لك.',
  upcoming: 'لا توجد عقود قادمة متاحة لك.',
  archive: 'لا توجد عقود في الأرشيف متاحة لك.',
}

/** One listing: the open view, the applied search (trimmed text, or null) and the end-date filter. */
interface Listing {
  readonly view: ContractView
  readonly q: string | null
  readonly endUnknown: boolean
}

function filterOf({ view, q, endUnknown }: Listing) {
  return { view, endUnknown, ...(q === null ? {} : { q }) }
}

/**
 * The contracts the server returns for this user. The list is whatever the server sends: this
 * component filters nothing and shows no total (rbac-authorization.md, section 7). The search
 * (P-23) and the views (current, upcoming, archive) are the server's too: `q` and `view` are sent,
 * and the rows that come back are shown. It opens on the current contracts.
 */
export function ContractsList({ onSessionEnded }: ContractsListProps) {
  const [contracts, setContracts] = useState<Contract[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [state, setState] = useState<LoadState>('loading')
  const searchId = useId()
  const viewsId = useId()
  const [text, setText] = useState('')
  const [applied, setApplied] = useState<Listing>({ view: 'current', q: null, endUnknown: false })
  const filtered = applied.q !== null || applied.endUnknown

  const probeView = useCallback<ViewProbe>((view, signal) => hasContracts({ view }, signal), [])
  const hasUpcoming = useHasUpcoming(probeView, applied, onSessionEnded)

  // A new object every time: the same listing asked for again is read again.
  function show(change: Partial<Listing>) {
    setContracts([])
    setNextCursor(null)
    setState('loading')
    setApplied({ ...applied, ...change })
  }

  function search(event: SyntheticEvent) {
    event.preventDefault()
    const q = text.trim().slice(0, CONTRACTS_Q_MAX)
    show({ q: q === '' ? null : q })
  }

  /** Another view, with the search and the filter that are applied; text typed and not searched is not sent. */
  function openView(view: ContractView) {
    show({ view })
  }

  function openFound(view: ContractView) {
    openView(view)
    // The button that was pressed goes away with the message.
    requestAnimationFrame(() => {
      document.getElementById(tabId(viewsId, view))?.focus()
    })
  }

  // Raised by every new listing and when the list is removed: the answer of an older listing,
  // a further page on its way included, is dropped.
  const round = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    round.current += 1
    void fetchContracts(null, controller.signal, filterOf(applied)).then((result) => {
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
    const result = await fetchContracts(nextCursor, undefined, filterOf(applied))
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
        <label className="check">
          <input
            type="checkbox"
            checked={applied.endUnknown}
            onChange={(event) => {
              show({ endUnknown: event.target.checked })
            }}
          />
          <span>{ONLY_END_UNKNOWN}</span>
        </label>
      </form>
      <ViewTabs
        id={viewsId}
        label="عرض العقود"
        view={applied.view}
        hasUpcoming={hasUpcoming}
        onSelect={openView}
      />
      <div role="tabpanel" id={panelId(viewsId)} aria-labelledby={tabId(viewsId, applied.view)} className="view-panel">
        {state === 'ready' && contracts.length === 0 && (
          <p className="muted">{filtered ? 'لا توجد عقود مطابقة.' : NOTHING[applied.view]}</p>
        )}
        {state === 'ready' && contracts.length === 0 && filtered && (
          <FoundElsewhere
            view={applied.view}
            probe={(view, signal) => hasContracts(filterOf({ ...applied, view }), signal)}
            onOpen={openFound}
            onSessionEnded={onSessionEnded}
          />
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
                  <td><ContractStatus contract={contract} /></td>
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
      </div>
    </section>
  )
}
