import { useId, useRef, useState, type SyntheticEvent } from 'react'

import type { ApiResult } from '../api/client'
import { isContractId } from '../api/contracts'
import type { City } from '../api/session'
import type { AdminPort, Page, PendingContract } from '../ports/admin'
import { formatDate, formatNumber } from '../utils/format'
import {
  AdminLoadStatus,
  DoneNotice,
  SampleBadge,
  failureText,
  useAdminData,
} from './admin/common'

interface QueueData {
  readonly page: Page<PendingContract>
  readonly cities: readonly City[]
}

async function readQueue(port: AdminPort, signal: AbortSignal): Promise<ApiResult<QueueData>> {
  const [page, cities] = await Promise.all([
    port.listPending(null, signal),
    port.listAssignableCities(signal),
  ])
  if (page.kind !== 'ok') {
    return page
  }
  if (cities.kind !== 'ok') {
    return cities
  }
  return { kind: 'ok', data: { page: page.data, cities: cities.data } }
}

const MAX_NUMBER_LENGTH = 64

/** The same rules the server applies (ConfirmIn), checked first so a typo costs no request. */
function numberProblem(value: string): string | null {
  const number = value.trim()
  if (number === '') {
    return 'أدخل رقم العقد.'
  }
  if (number.length > MAX_NUMBER_LENGTH) {
    return 'رقم العقد أطول من المسموح.'
  }
  if (number.startsWith('DOC-')) {
    return 'الرقم المؤقت «DOC-…» لا يُقبل؛ أدخل رقم العقد الفعلي.'
  }
  if (/[\x00-\x1f\x7f]/.test(number)) {
    return 'رقم العقد يحتوي على محارف غير مسموح بها.'
  }
  return null
}

const percent = (value: number): string => `${formatNumber(Math.round(value * 100))}٪`

interface PendingRowProps {
  readonly port: AdminPort
  readonly cities: readonly City[]
  readonly contract: PendingContract
  readonly onConfirmed: (contract: PendingContract, city: City, number: string) => void
  readonly onGone: () => void
  readonly onSessionEnded: () => void
}

function PendingRow({ port, cities, contract, onConfirmed, onGone, onSessionEnded }: PendingRowProps) {
  const cityId = useId()
  const numberId = useId()
  const problemId = useId()
  const suggested = contract.suggestion?.city.id ?? ''
  const [choice, setChoice] = useState(cities.some((city) => city.id === suggested) ? suggested : '')
  const renewsId = useId()
  const [number, setNumber] = useState(contract.numberReading?.value ?? '')
  const [renews, setRenews] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function confirm(event: SyntheticEvent) {
    event.preventDefault()
    const city = cities.find((item) => item.id === choice)
    if (city === undefined) {
      setProblem('اختر مدينة.')
      return
    }
    const local = numberProblem(number)
    if (local !== null) {
      setProblem(local)
      return
    }
    const renewsValue = renews.trim()
    if (renewsValue !== '' && !isContractId(renewsValue)) {
      setProblem('معرّف العقد المجدَّد غير صالح.')
      return
    }
    setBusy(true)
    setProblem(null)
    const contractNumber = number.trim()
    const result = await port.confirmPending(
      contract.id,
      renewsValue === ''
        ? { cityId: city.id, contractNumber }
        : { cityId: city.id, contractNumber, renewsContractId: renewsValue },
    )
    if (result.kind === 'ok') {
      onConfirmed(contract, city, contractNumber)
      return
    }
    setBusy(false)
    if (result.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    setProblem(
      failureText(result, {
        conflict: renewsValue === '' ? 'رقم العقد مستخدم لعقد آخر.' : 'تعارض: رقم العقد مستخدم، أو العقد المجدَّد مرتبط بتجديد آخر.',
        invalid: 'رقم العقد أو المدينة غير صالحة.',
        notFound:
          renewsValue === ''
            ? 'لم يعد هذا العقد بانتظار التأكيد. حُدّثت القائمة.'
            : 'العقد لم يعد بانتظار التأكيد، أو العقد المجدَّد غير موجود أو خارج صلاحيتك.',
      }),
    )
    if (result.kind === 'notFound' && renewsValue === '') {
      onGone()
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
          <>
            {contract.suggestion.city.nameAr}
            <span className="table__secondary">الثقة {percent(contract.suggestion.confidence)}</span>
          </>
        )}
      </td>
      <td>
        {contract.numberReading === null ? (
          <span className="muted">لم يُستخرج رقم</span>
        ) : (
          <>
            <bdi dir="ltr" className="table__code">
              {contract.numberReading.value}
            </bdi>
            <span className="table__secondary">
              صفحة {formatNumber(contract.numberReading.page)} · الثقة{' '}
              {percent(contract.numberReading.confidence)}
            </span>
          </>
        )}
      </td>
      <td>{formatNumber(contract.pageCount)}</td>
      <td>{formatDate(contract.receivedAt)}</td>
      <td>
        <form className="row-form" onSubmit={(event) => void confirm(event)} noValidate>
          <label className="form__label" htmlFor={cityId}>
            المدينة
          </label>
          <select
            id={cityId}
            className="select"
            value={choice}
            disabled={busy}
            aria-describedby={problem === null ? undefined : problemId}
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
          <label className="form__label" htmlFor={numberId}>
            رقم العقد
          </label>
          <input
            id={numberId}
            className="form__input"
            dir="ltr"
            autoComplete="off"
            maxLength={MAX_NUMBER_LENGTH}
            value={number}
            disabled={busy}
            aria-invalid={problem !== null}
            aria-describedby={problem === null ? undefined : problemId}
            onChange={(event) => {
              setNumber(event.target.value)
            }}
          />
          <label className="form__label" htmlFor={renewsId}>
            يجدد عقد رقم (اختياري)
          </label>
          <input
            id={renewsId}
            className="form__input"
            dir="ltr"
            autoComplete="off"
            maxLength={36}
            placeholder="معرّف العقد"
            value={renews}
            disabled={busy}
            aria-describedby={problem === null ? undefined : problemId}
            onChange={(event) => {
              setRenews(event.target.value)
            }}
          />
          <button type="submit" className="button button--primary" disabled={busy}>
            تأكيد المدينة والرقم
          </button>
          {problem !== null && (
            <p id={problemId} className="problem" role="alert">
              {problem}
            </p>
          )}
        </form>
      </td>
    </tr>
  )
}

/**
 * Contracts that wait in the reserved UNASSIGNED city. The administrator confirms or corrects the
 * suggested city and the number read from the document in one action (OPEN-23).
 */
export function PendingCityQueue({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data, reload } = useAdminData(readQueue, onSessionEnded)
  const [more, setMore] = useState<{ items: PendingContract[]; cursor: string | null } | null>(null)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  // One page request at a time; a refresh makes any answer still on its way stale.
  const pageRound = useRef(0)
  const pageBusy = useRef(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)

  const ready = data.state === 'ready' ? data : null
  const items = ready === null ? [] : [...ready.data.page.items, ...(more?.items ?? [])]
  const cursor = more === null ? (ready?.data.page.nextCursor ?? null) : more.cursor

  function refresh() {
    pageRound.current += 1
    pageBusy.current = false
    setLoadingMore(false)
    setMore(null)
    setMoreProblem(null)
    reload()
  }

  async function loadMore() {
    if (ready === null || cursor === null || pageBusy.current) {
      return
    }
    const round = pageRound.current
    pageBusy.current = true
    setLoadingMore(true)
    const result = await ready.port.listPending(cursor)
    // A stale answer (a refresh came in between) touches no state: the request of the current
    // round may be in flight, and only that one clears the busy flag.
    if (round !== pageRound.current) {
      return
    }
    pageBusy.current = false
    setLoadingMore(false)
    if (result.kind === 'ok') {
      setMoreProblem(null)
      setMore({ items: [...(more?.items ?? []), ...result.data.items], cursor: result.data.nextCursor })
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setMoreProblem(failureText(result))
    }
  }

  function handleConfirmed(contract: PendingContract, city: City, number: string) {
    setNoticeRound((count) => count + 1)
    setNotice(`تم تأكيد العقد ${contract.contractNumber}: المدينة ${city.nameAr}، الرقم ${number}.`)
    refresh()
  }

  return (
    <section className="admin__panel" aria-labelledby="pending-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="pending-title" className="admin__subtitle">
          العقود بانتظار تأكيد المدينة
        </h3>
        <SampleBadge data={data} label="قائمة العقود بانتظار المدينة" />
      </div>
      <p className="muted">
        كل عقد جديد يبدأ في المدينة المحجوزة «غير مسندة» برقم مؤقت. يؤكد المدير المدينة ورقم العقد
        المستخرج أو يصححهما معًا؛ الاقتراح لا يمنح وصولًا بحد ذاته.
      </p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة العقود بانتظار المدينة" />
      {ready !== null && items.length === 0 && (
        <p className="muted">لا توجد عقود بانتظار المدينة.</p>
      )}
      {ready !== null && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">عقود بانتظار تأكيد المدينة</caption>
            <thead>
              <tr>
                <th scope="col">الرقم المؤقت</th>
                <th scope="col">المدينة المقترحة</th>
                <th scope="col">الرقم المستخرج</th>
                <th scope="col">الصفحات</th>
                <th scope="col">تاريخ الاستلام</th>
                <th scope="col">التأكيد</th>
              </tr>
            </thead>
            <tbody>
              {items.map((contract) => (
                <PendingRow
                  key={contract.id}
                  port={ready.port}
                  cities={ready.data.cities}
                  contract={contract}
                  onConfirmed={handleConfirmed}
                  onGone={refresh}
                  onSessionEnded={onSessionEnded}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ready !== null && cursor !== null && (
        <button
          type="button"
          className="button"
          disabled={loadingMore}
          onClick={() => void loadMore()}
        >
          عرض المزيد
        </button>
      )}
      {moreProblem !== null && (
        <p className="problem" role="alert">
          {moreProblem}
        </p>
      )}
    </section>
  )
}
