import { useCallback, useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router'

import {
  CONFIRMATIONS,
  DEFAULT_QUERY,
  Q_MAX,
  SORT_KEYS,
  fetchAdminContracts,
  hasAdminContracts,
  type AdminContract,
  type AdminContractsQuery,
  type Confirmation,
  type Confirmer,
  type SortKey,
} from '../api/adminContracts'
import { fetchActiveCities } from '../api/cities'
import type { ContractView } from '../api/contracts'
import type { City, Me } from '../api/session'
import { hasAnyPermission, PERMISSION } from '../auth/permissions'
import { CONTRACT_STATUSES, HIDDEN_CONTRACT, STATUS_LABELS, type KnownStatus } from '../components/contractStatus'
import { ContractStatus } from '../components/ContractStatusBadge'
import {
  FoundElsewhere,
  panelId,
  tabId,
  useHasUpcoming,
  ViewTabs,
  type ViewProbe,
} from '../components/ContractViews'
import { ContractDate, ONLY_END_UNKNOWN, ShowroomName } from '../components/UnconfirmedDate'
import { formatDate, formatNumber, formatRiyal } from '../utils/format'

const CONFIRMATION_LABELS: Readonly<Record<Confirmation, string>> = {
  pending: 'بانتظار المدينة والرقم',
  terms_unconfirmed: 'الشروط غير مؤكدة',
  needs_review: 'يحتاج مراجعة',
  confirmed: 'مؤكد',
}

const CONFIRMATION_BADGES: Readonly<Record<Confirmation, string>> = {
  pending: 'badge',
  terms_unconfirmed: 'badge',
  needs_review: 'badge badge--down',
  confirmed: 'badge badge--ok',
}

const SORT_LABELS: Readonly<Record<SortKey, string>> = {
  contract_number: 'رقم العقد',
  effective_to: 'تاريخ النهاية',
  annual_rent: 'الأجرة السنوية',
  created_at: 'تاريخ الإضافة',
}

const NOT_STATED = 'غير مذكور في العقد'

type Load =
  | { readonly state: 'loading' }
  | { readonly state: 'ready' }
  /** 403 or 404: one neutral view. */
  | { readonly state: 'denied' }
  | { readonly state: 'limited' }
  /** 422: a filter the server refused (or a cursor of other filters). */
  | { readonly state: 'invalid' }
  | { readonly state: 'error'; readonly requestId: string | null }

function isOneOf<T extends string>(list: readonly T[], value: string): value is T {
  return (list as readonly string[]).includes(value)
}

function ConfirmedBy({ by, at }: { readonly by: Confirmer | null; readonly at: string | null }) {
  if (at === null) {
    return <>—</>
  }
  return (
    <>
      {formatDate(at.slice(0, 10))}
      {by !== null && (
        <>
          {' '}
          — <bdi>{by.displayName}</bdi>
        </>
      )}
    </>
  )
}

/** A value read from the document that no person confirmed: shown as read, and said so. */
function AsRead({ value }: { readonly value: string | null }) {
  if (value === null) {
    return <>—</>
  }
  return (
    <>
      <bdi className="showroom-name">{value}</bdi> <span className="unconfirmed">(كما قُرئ من المستند)</span>
    </>
  )
}

interface RowProps {
  readonly contract: AdminContract
  readonly canConfirmFirst: boolean
  readonly canConfirmTerms: boolean
}

function ContractRow({ contract, canConfirmFirst, canConfirmTerms }: RowProps) {
  const pending = contract.confirmation === 'pending'
  return (
    <tr>
      <td className="table__code">
        {contract.city !== null ? (
          <Link to={`/contracts/${contract.id}`} dir="ltr">
            {contract.contractNumber}
          </Link>
        ) : (
          <bdi dir="ltr">{contract.contractNumber}</bdi>
        )}
        {contract.archived && (
          <>
            {' '}
            <span className="badge">{HIDDEN_CONTRACT}</span>
          </>
        )}
      </td>
      <td>
        <ShowroomName contract={contract} />
      </td>
      <td>{contract.city === null ? <span className="muted">بانتظار المدينة</span> : contract.city.nameAr}</td>
      <td>
        <ContractStatus contract={contract} />
      </td>
      <td>
        <span className={CONFIRMATION_BADGES[contract.confirmation]}>
          {CONFIRMATION_LABELS[contract.confirmation]}
        </span>
      </td>
      <td className="table__code">
        <ContractDate contract={contract} field="effective_from" /> –{' '}
        {contract.endNotStated ? <span>{NOT_STATED}</span> : <ContractDate contract={contract} field="effective_to" />}
      </td>
      <td className="table__code">
        {contract.rentNotStated ? <span>{NOT_STATED}</span> : formatRiyal(contract.annualRent)}
      </td>
      <td>
        <details>
          <summary aria-label={`تفاصيل العقد ${contract.contractNumber}`}>تفاصيل</summary>
          <dl className="fields">
            <dt>المستأجر</dt>
            <dd>
              <AsRead value={contract.lesseeName} />
            </dd>
            <dt>رقم الوحدة</dt>
            <dd>
              <AsRead value={contract.unitNumber} />
            </dd>
            <dt>البداية بالهجري</dt>
            <dd dir="ltr">{contract.startHijri ?? '—'}</dd>
            <dt>النهاية بالهجري</dt>
            <dd dir="ltr">{contract.endHijri ?? '—'}</dd>
            <dt>النسخة</dt>
            <dd>
              {contract.version === 0
                ? 'لم تُعالج أي نسخة بعد'
                : `${formatNumber(contract.version)} من ${formatNumber(contract.versionCount)}`}
              {contract.newerVersionPending && <> — توجد نسخة أحدث لم تُعالج بعد</>}
            </dd>
            <dt>الصفحات</dt>
            <dd>{formatNumber(contract.pageCount)}</dd>
            <dt>تأكيد الرقم</dt>
            <dd>
              <ConfirmedBy by={contract.numberConfirmedBy} at={contract.numberConfirmedAt} />
            </dd>
            <dt>تأكيد الشروط</dt>
            <dd>
              <ConfirmedBy by={contract.termsConfirmedBy} at={contract.termsConfirmedAt} />
            </dd>
            <dt>أُضيف في</dt>
            <dd>{formatDate(contract.createdAt.slice(0, 10))}</dd>
          </dl>
        </details>
      </td>
      <td>
        {/* Links only: each route checks its own permission again. */}
        {pending && canConfirmFirst && (
          <Link to="/admin/pending" aria-label={`تأكيد المدينة والرقم للعقد ${contract.contractNumber}`}>
            تأكيد المدينة والرقم
          </Link>
        )}
        {!pending && canConfirmTerms && (
          <Link
            to={`/admin/terms?contract=${contract.id}`}
            aria-label={`تأكيد أو تصحيح الشروط للعقد ${contract.contractNumber}`}
          >
            تأكيد أو تصحيح الشروط
          </Link>
        )}
      </td>
    </tr>
  )
}

interface Draft {
  readonly q: string
  readonly cityId: string
  readonly status: string
  readonly endUnknown: boolean
  readonly confirmation: string
  readonly sort: SortKey
  readonly descending: boolean
}

const EMPTY_DRAFT: Draft = {
  q: '',
  cityId: '',
  status: '',
  endUnknown: false,
  confirmation: '',
  sort: DEFAULT_QUERY.sort,
  descending: false,
}

/** The view that holds the contracts of a status. */
const VIEW_OF: Readonly<Record<KnownStatus, ContractView>> = {
  active: 'current',
  not_started: 'upcoming',
  expired: 'archive',
  renewed: 'archive',
}

/** The filters as applied. A chosen status opens the view that holds it; else `view` stays. */
function queryOf(draft: Draft, view: ContractView): AdminContractsQuery {
  const q = draft.q.trim().slice(0, Q_MAX)
  const status = isOneOf<KnownStatus>(CONTRACT_STATUSES, draft.status) ? draft.status : null
  return {
    view: status === null ? view : VIEW_OF[status],
    endUnknown: draft.endUnknown,
    q: q === '' ? null : q,
    cityId: draft.cityId === '' ? null : draft.cityId,
    status,
    confirmation: isOneOf<Confirmation>(CONFIRMATIONS, draft.confirmation) ? draft.confirmation : null,
    sort: draft.sort,
    descending: draft.descending,
  }
}

/**
 * The full contracts table (P-23, `contract:read_details`). Filters, order and pages are the
 * server's: this screen sends them and shows what comes back, with the server's own total. The
 * actions are links to the screens that do them; each of those checks its permission again.
 */
export function AdminContractsScreen({
  me,
  onSessionEnded,
}: {
  readonly me: Me
  readonly onSessionEnded: () => void
}) {
  const canConfirmTerms = hasAnyPermission(me, [PERMISSION.contractConfirmTerms])
  const canConfirmFirst = canConfirmTerms && hasAnyPermission(me, [PERMISSION.contractAssignCity])
  // GET /api/cities answers only these two permissions; without them there is no city filter.
  const canListCities = hasAnyPermission(me, [PERMISSION.contractAssignCity, PERMISSION.userManageCities])

  const formId = useId()
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT)
  const [query, setQuery] = useState<AdminContractsQuery>(DEFAULT_QUERY)
  const [cities, setCities] = useState<readonly City[]>([])
  const [rows, setRows] = useState<readonly AdminContract[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [total, setTotal] = useState<number | null>(null)
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  // Raised by every new listing and when the table is removed: an answer of an older one (a
  // page on its way) is dropped, and its request is ended.
  const round = useRef(0)
  const more = useRef<AbortController | null>(null)

  useEffect(() => {
    if (!canListCities) {
      return
    }
    const controller = new AbortController()
    void fetchActiveCities(controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        setCities(result.data)
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      }
      // Any other failure: the table works without the city filter.
    })
    return () => {
      controller.abort()
    }
  }, [canListCities, onSessionEnded])

  useEffect(() => {
    const controller = new AbortController()
    round.current += 1
    void fetchAdminContracts(query, null, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      setLoadingMore(false)
      switch (result.kind) {
        case 'ok':
          setRows(result.data.items)
          setCursor(result.data.nextCursor)
          setTotal(result.data.total)
          setLoad({ state: 'ready' })
          break
        case 'unauthorized':
          onSessionEnded()
          break
        case 'forbidden':
        case 'notFound':
          setLoad({ state: 'denied' })
          break
        case 'limited':
          setLoad({ state: 'limited' })
          break
        case 'invalid':
          setLoad({ state: 'invalid' })
          break
        case 'conflict':
        case 'error':
          setLoad({ state: 'error', requestId: result.kind === 'error' ? (result.requestId ?? null) : null })
          break
      }
    })
    return () => {
      controller.abort()
      round.current += 1
      more.current?.abort()
    }
  }, [query, onSessionEnded])

  const probeView = useCallback<ViewProbe>(
    (view, signal) => hasAdminContracts({ ...DEFAULT_QUERY, view }, signal),
    [],
  )
  const hasUpcoming = useHasUpcoming(probeView, query, onSessionEnded)

  // A new object every time: the same filters applied again read the list again.
  function show(next: AdminContractsQuery) {
    setRows([])
    setCursor(null)
    setTotal(null)
    setMoreProblem(null)
    setLoad({ state: 'loading' })
    setQuery(next)
  }

  function apply(event: SyntheticEvent) {
    event.preventDefault()
    show(queryOf(draft, query.view))
  }

  /** Another view with the applied filters, except the status: that belongs to one view. */
  function openView(view: ContractView) {
    setDraft({ ...draft, status: '' })
    show({ ...query, view, status: null })
  }

  function openFound(view: ContractView) {
    openView(view)
    // The button that was pressed goes away with the message.
    requestAnimationFrame(() => {
      document.getElementById(tabId(formId, view))?.focus()
    })
  }

  async function loadMore() {
    if (cursor === null || loadingMore) {
      return
    }
    const mine = round.current
    setLoadingMore(true)
    setMoreProblem(null)
    const controller = new AbortController()
    more.current = controller
    const result = await fetchAdminContracts(query, cursor, controller.signal)
    if (mine !== round.current) {
      return
    }
    setLoadingMore(false)
    if (result.kind === 'ok') {
      setRows((shown) => [...shown, ...result.data.items])
      setCursor(result.data.nextCursor)
      setTotal(result.data.total)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else if (result.kind === 'limited') {
      setMoreProblem('حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.')
    } else {
      setMoreProblem('تعذّر تحميل المزيد. طبّق المرشحات من جديد.')
    }
  }

  const ready = load.state === 'ready'

  return (
    <section className="admin__panel" aria-labelledby="all-contracts-title" aria-busy={load.state === 'loading'}>
      <h3 id="all-contracts-title" className="admin__subtitle">
        كل العقود
      </h3>
      <p className="muted">
        العقود التي يسمح لك الخادم بقراءتها، ومنها ما ينتظر التأكيد. اسم المستأجر ورقم الوحدة كما قُرئا
        من المستند، ولم يؤكدهما أحد.
      </p>

      <form className="filters" onSubmit={apply} aria-label="ترشيح العقود وترتيبها">
        <label className="field" htmlFor={`${formId}-q`}>
          <span>رقم العقد أو اسم المعرض</span>
          <input
            id={`${formId}-q`}
            className="form__input"
            type="search"
            autoComplete="off"
            maxLength={Q_MAX}
            value={draft.q}
            onChange={(event) => {
              setDraft({ ...draft, q: event.target.value.slice(0, Q_MAX) })
            }}
          />
        </label>
        {cities.length > 0 && (
          <label className="field" htmlFor={`${formId}-city`}>
            <span>المدينة</span>
            <select
              id={`${formId}-city`}
              className="select"
              value={draft.cityId}
              onChange={(event) => {
                setDraft({ ...draft, cityId: event.target.value })
              }}
            >
              <option value="">كل المدن</option>
              {cities.map((city) => (
                <option key={city.id} value={city.id}>
                  {city.nameAr}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="field" htmlFor={`${formId}-status`}>
          <span>الحالة</span>
          <select
            id={`${formId}-status`}
            className="select"
            value={draft.status}
            onChange={(event) => {
              setDraft({ ...draft, status: event.target.value })
            }}
          >
            <option value="">كل الحالات</option>
            {CONTRACT_STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </select>
        </label>
        <label className="field" htmlFor={`${formId}-confirmation`}>
          <span>حالة التأكيد</span>
          <select
            id={`${formId}-confirmation`}
            className="select"
            value={draft.confirmation}
            onChange={(event) => {
              setDraft({ ...draft, confirmation: event.target.value })
            }}
          >
            <option value="">الكل</option>
            {CONFIRMATIONS.map((confirmation) => (
              <option key={confirmation} value={confirmation}>
                {CONFIRMATION_LABELS[confirmation]}
              </option>
            ))}
          </select>
        </label>
        <label className="field" htmlFor={`${formId}-sort`}>
          <span>الترتيب حسب</span>
          <select
            id={`${formId}-sort`}
            className="select"
            value={draft.sort}
            onChange={(event) => {
              const sort = event.target.value
              if (isOneOf<SortKey>(SORT_KEYS, sort)) {
                setDraft({ ...draft, sort })
              }
            }}
          >
            {SORT_KEYS.map((key) => (
              <option key={key} value={key}>
                {SORT_LABELS[key]}
              </option>
            ))}
          </select>
        </label>
        <label className="field" htmlFor={`${formId}-direction`}>
          <span>اتجاه الترتيب</span>
          <select
            id={`${formId}-direction`}
            className="select"
            value={draft.descending ? 'desc' : 'asc'}
            onChange={(event) => {
              setDraft({ ...draft, descending: event.target.value === 'desc' })
            }}
          >
            <option value="asc">تصاعدي</option>
            <option value="desc">تنازلي</option>
          </select>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={draft.endUnknown}
            onChange={(event) => {
              setDraft({ ...draft, endUnknown: event.target.checked })
            }}
          />
          <span>{ONLY_END_UNKNOWN}</span>
        </label>
        <button type="submit" className="button button--primary">
          تطبيق
        </button>
      </form>

      <ViewTabs
        id={formId}
        label="عرض العقود"
        view={query.view}
        hasUpcoming={hasUpcoming}
        onSelect={openView}
      />
      <div role="tabpanel" id={panelId(formId)} aria-labelledby={tabId(formId, query.view)} className="view-panel">
        <p role="status" className="muted">
          {ready && total !== null
            ? `عدد العقود المطابقة: ${formatNumber(total)}، المعروض منها: ${formatNumber(rows.length)}`
            : ''}
        </p>
        {load.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
        {load.state === 'denied' && (
          <p className="problem" role="alert">
            لا تملك صلاحية عرض جدول العقود.
          </p>
        )}
        {load.state === 'limited' && (
          <p className="problem" role="alert">
            حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.
          </p>
        )}
        {load.state === 'invalid' && (
          <p className="problem" role="alert">
            رفض الخادم المرشحات. عدّلها ثم طبّقها من جديد.
          </p>
        )}
        {load.state === 'error' && (
          <div className="problem" role="alert">
            <p>تعذّر تحميل جدول العقود.</p>
            {load.requestId !== null && (
              <p>
                رقم الطلب: <code dir="ltr">{load.requestId}</code>
              </p>
            )}
          </div>
        )}
        {ready && rows.length === 0 && <p className="muted">لا توجد عقود مطابقة.</p>}
        {ready && rows.length === 0 && (query.q !== null || query.endUnknown) && query.status === null && (
          <FoundElsewhere
            view={query.view}
            probe={(view, signal) => hasAdminContracts({ ...query, view }, signal)}
            onOpen={openFound}
            onSessionEnded={onSessionEnded}
          />
        )}
        {ready && rows.length > 0 && (
          <div className="table-scroll">
            <table className="table">
              <caption className="visually-hidden">كل العقود بتفاصيلها</caption>
              <thead>
                <tr>
                  <th scope="col">رقم العقد</th>
                  <th scope="col">المعرض</th>
                  <th scope="col">المدينة</th>
                  <th scope="col">الحالة</th>
                  <th scope="col">التأكيد</th>
                  <th scope="col">المدة</th>
                  <th scope="col">الأجرة السنوية</th>
                  <th scope="col">تفاصيل</th>
                  <th scope="col">الإجراءات</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((contract) => (
                  <ContractRow
                    key={contract.id}
                    contract={contract}
                    canConfirmFirst={canConfirmFirst}
                    canConfirmTerms={canConfirmTerms}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
        {ready && cursor !== null && (
          <button type="button" className="button" disabled={loadingMore} onClick={() => void loadMore()}>
            عرض المزيد
          </button>
        )}
        {moreProblem !== null && (
          <p className="problem" role="alert">
            {moreProblem}
          </p>
        )}
      </div>
    </section>
  )
}
