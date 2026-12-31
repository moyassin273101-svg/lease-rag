import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router'

import { isContractId } from '../api/contracts'
import { CONTRACT_STATUSES, STATUS_LABELS } from '../components/contractStatus'
import { StatusBadge } from '../components/ContractStatusBadge'
import { MockBadge } from '../components/MockBadge'
import { NewerVersionNotice } from '../components/NewerVersionNotice'
import { NotAvailable } from '../components/NotAvailable'
import {
  loadSearchClient,
  SEARCH_DEFAULT_LIMIT,
  SEARCH_MAX_QUERY_LENGTH,
  type SearchResult,
  type SearchStatus,
} from '../ports/search'
import { usePort } from '../ports/usePort'
import { formatNumber } from '../utils/format'
import { splitHighlights } from '../utils/highlight'

const STATUS_CHOICES: readonly SearchStatus[] = [...CONTRACT_STATUSES, 'any']

type SearchState =
  | { readonly state: 'idle' }
  | { readonly state: 'searching' }
  | { readonly state: 'ready'; readonly results: readonly SearchResult[]; readonly status: SearchStatus }
  | { readonly state: 'limited' }
  | { readonly state: 'invalid' }
  | { readonly state: 'error'; readonly requestId: string | null }

interface SearchScreenProps {
  readonly onSessionEnded: () => void
}

/**
 * Search over the contracts the server lets this user see. The query goes only into the POST
 * body: never into the address, the history state, or the document title, and no message on
 * this screen repeats it. One request at a time.
 */
export function SearchScreen({ onSessionEnded }: SearchScreenProps) {
  const inputId = useId()
  const counterId = useId()
  const statusId = useId()
  const client = usePort(loadSearchClient)
  const inFlight = useRef(false)
  const pending = useRef<AbortController | null>(null)
  useEffect(
    () => () => {
      pending.current?.abort()
    },
    [],
  )
  const [query, setQuery] = useState('')
  // It opens on the current contracts (bulk-import-design.md, 6.2).
  const [status, setStatus] = useState<SearchStatus>('active')
  const [search, setSearch] = useState<SearchState>({ state: 'idle' })

  const trimmed = query.trim()
  const ready = client.state === 'ready'
  const searching = search.state === 'searching'

  async function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault()
    if (client.state !== 'ready' || inFlight.current || trimmed === '') {
      return
    }
    inFlight.current = true
    const controller = new AbortController()
    pending.current = controller
    setSearch({ state: 'searching' })
    try {
      const outcome = await client.port.search(
        { query: trimmed.slice(0, SEARCH_MAX_QUERY_LENGTH), limit: SEARCH_DEFAULT_LIMIT, status },
        controller.signal,
      )
      // The screen was left while the search ran: nothing to show, and no session change.
      if (controller.signal.aborted) {
        return
      }
      switch (outcome.kind) {
        case 'ok':
          setSearch({ state: 'ready', results: outcome.data.results, status })
          break
        case 'unauthorized':
          onSessionEnded()
          break
        case 'limited':
          setSearch({ state: 'limited' })
          break
        case 'invalid':
          setSearch({ state: 'invalid' })
          break
        case 'error':
          setSearch({ state: 'error', requestId: outcome.requestId ?? null })
          break
      }
    } catch {
      if (!controller.signal.aborted) {
        setSearch({ state: 'error', requestId: null })
      }
    } finally {
      inFlight.current = false
      pending.current = null
    }
  }

  return (
    <section className="panel" aria-labelledby="search-title" aria-busy={searching}>
      <div className="panel__head">
        <h2 id="search-title" className="panel__title">
          البحث في العقود
        </h2>
        {client.state === 'ready' && client.port.mock && <MockBadge label="نتائج البحث" />}
      </div>
      {client.state === 'unavailable' && <NotAvailable what="البحث" />}

      <form className="search__form" role="search" onSubmit={(event) => void submit(event)}>
        <label className="form__label" htmlFor={inputId}>
          عبارة البحث
        </label>
        <input
          id={inputId}
          className="form__input"
          type="search"
          autoComplete="off"
          maxLength={SEARCH_MAX_QUERY_LENGTH}
          value={query}
          disabled={!ready}
          aria-describedby={counterId}
          onChange={(event) => {
            setQuery(event.target.value.slice(0, SEARCH_MAX_QUERY_LENGTH))
          }}
        />
        <p id={counterId} className="muted form__hint">
          {formatNumber(query.length)} / {formatNumber(SEARCH_MAX_QUERY_LENGTH)} حرفًا. تُرسل العبارة
          في متن الطلب فقط.
        </p>
        <label className="field" htmlFor={statusId}>
          <span>حالة العقد</span>
          <select
            id={statusId}
            className="select"
            value={status}
            disabled={!ready}
            onChange={(event) => {
              const chosen = STATUS_CHOICES.find((choice) => choice === event.target.value)
              if (chosen !== undefined) {
                setStatus(chosen)
              }
            }}
          >
            {STATUS_CHOICES.map((choice) => (
              <option key={choice} value={choice}>
                {choice === 'any' ? 'كل الحالات' : STATUS_LABELS[choice]}
              </option>
            ))}
          </select>
        </label>
        <button
          type="submit"
          className="button button--primary"
          disabled={!ready || searching || trimmed === ''}
        >
          بحث
        </button>
      </form>

      <p className="visually-hidden" role="status">
        {search.state === 'ready' ? `عدد النتائج: ${formatNumber(search.results.length)}` : ''}
      </p>
      {searching && <p className="muted">جارٍ البحث…</p>}
      {search.state === 'limited' && (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا
        </p>
      )}
      {search.state === 'invalid' && (
        <p className="problem" role="alert">
          عبارة البحث غير صالحة.
        </p>
      )}
      {search.state === 'error' && (
        <div className="problem" role="alert">
          <p>تعذّر البحث.</p>
          {search.requestId !== null && (
            <p>
              رقم الطلب: <code dir="ltr">{search.requestId}</code>
            </p>
          )}
        </div>
      )}
      {search.state === 'ready' && search.results.length === 0 && (
        <p className="muted">لا توجد نتائج.</p>
      )}
      {search.state === 'ready' && search.results.length === 0 && search.status !== 'any' && (
        <p className="muted">
          شمل البحث العقود بحالة «{STATUS_LABELS[search.status]}» فقط. اختر «كل الحالات» للبحث في غيرها.
        </p>
      )}
      {search.state === 'ready' && search.results.length > 0 && (
        <ol className="search__results" aria-label="نتائج البحث">
          {search.results.map((result) => (
            <SearchResultItem
              key={`${result.contractId}-${String(result.page)}`}
              result={result}
            />
          ))}
        </ol>
      )}
    </section>
  )
}

function SearchResultItem({ result }: { readonly result: SearchResult }) {
  return (
    <li className="search__result">
      <p className="search__meta">
        {isContractId(result.contractId) ? (
          <Link to={`/contracts/${result.contractId}`} dir="ltr" className="table__code">
            {result.contractNumber}
          </Link>
        ) : (
          <span dir="ltr" className="table__code">
            {result.contractNumber}
          </span>
        )}
        {result.status !== null && <StatusBadge status={result.status} />}
        <span>{result.cityName}</span>
        <span>صفحة {formatNumber(result.page)}</span>
      </p>
      {result.newerVersionPending && <NewerVersionNotice />}
      <p className="search__snippet">
        {splitHighlights(result.snippet, result.highlights).map((segment, index) =>
          segment.marked ? (
            <mark key={index}>{segment.text}</mark>
          ) : (
            <span key={index}>{segment.text}</span>
          ),
        )}
      </p>
    </li>
  )
}
