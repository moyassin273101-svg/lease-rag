import { useRef, useState } from 'react'
import { Link } from 'react-router'

import type { ApiResult } from '../api/client'
import type { AdminPort, AttentionItem, Page } from '../ports/admin'
import { formatDate, formatNumber } from '../utils/format'
import { AdminLoadStatus, SampleBadge, failureText, useAdminData } from './admin/common'

const readAttention = (port: AdminPort, signal: AbortSignal): Promise<ApiResult<Page<AttentionItem>>> =>
  port.listAttention(null, signal)

// An error class name such as `OcrError`. Anything else is not shown (it could carry a message).
const SAFE_CODE = /^[A-Za-z][A-Za-z0-9_.]{0,63}$/

/** `reason` is a code; the known ones get an Arabic label, the rest show the code itself. */
function ReasonText({ reason }: { readonly reason: string }) {
  if (reason === 'no_searchable_text') {
    return <>لا يوجد نص قابل للبحث</>
  }
  if (reason === 'a1_page_image_too_large') {
    // A page whose picture is over the size cap even at the lowest resolution (noise, or a
    // very large page). Trying again gives the same result: the file itself has to change.
    // The text does not say "upload it again": the application has no upload yet (P-23).
    return (
      <>
        صورة إحدى الصفحات أكبر من الحد المسموح حتى بعد تصغيرها. يحتاج المستند إلى نسخة جديدة ممسوحة
        ضوئيًا بدقة أقل أو بحجم صفحة أصغر؛ تواصل مع مسؤول النظام لإدخالها.
      </>
    )
  }
  if (!SAFE_CODE.test(reason)) {
    return <>فشلت المعالجة</>
  }
  return (
    <>
      فشلت المعالجة{' '}
      <code dir="ltr" className="table__code">
        {reason}
      </code>
    </>
  )
}

/** Document versions whose processing failed for good or produced no searchable text. */
export function NeedsAttention({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data } = useAdminData(readAttention, onSessionEnded)
  const [more, setMore] = useState<{ items: AttentionItem[]; cursor: string | null } | null>(null)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  // One page request at a time; a refresh makes any answer still on its way stale.
  const pageRound = useRef(0)
  const pageBusy = useRef(false)

  const ready = data.state === 'ready' ? data : null
  const items = ready === null ? [] : [...ready.data.items, ...(more?.items ?? [])]
  const cursor = more === null ? (ready?.data.nextCursor ?? null) : more.cursor

  async function loadMore() {
    if (ready === null || cursor === null || pageBusy.current) {
      return
    }
    const round = pageRound.current
    pageBusy.current = true
    setLoadingMore(true)
    const result = await ready.port.listAttention(cursor)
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

  return (
    <section className="admin__panel" aria-labelledby="attention-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="attention-title" className="admin__subtitle">
          نسخ بحاجة إلى متابعة
        </h3>
        <SampleBadge data={data} label="قائمة النسخ بحاجة إلى متابعة" />
      </div>
      <p className="muted">
        نسخ عقود فشلت معالجتها نهائيًا أو لم يُستخرج منها نص قابل للبحث. يبقى البحث على النسخة
        الحالية السابقة.
      </p>
      <AdminLoadStatus data={data} what="قائمة النسخ بحاجة إلى متابعة" />
      {ready !== null && items.length === 0 && <p className="muted">لا توجد نسخ بحاجة إلى متابعة.</p>}
      {ready !== null && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">نسخ بحاجة إلى متابعة</caption>
            <thead>
              <tr>
                <th scope="col">رقم العقد</th>
                <th scope="col">المدينة</th>
                <th scope="col">النسخة</th>
                <th scope="col">السبب</th>
                <th scope="col">منذ</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={`${item.contractId}-${String(item.version)}`}>
                  <td>
                    <Link to={`/contracts/${item.contractId}`}>
                      <bdi dir="ltr">{item.contractNumber}</bdi>
                    </Link>
                  </td>
                  <td>{item.city.nameAr}</td>
                  <td>{formatNumber(item.version)}</td>
                  <td>
                    <ReasonText reason={item.reason} />
                  </td>
                  <td>{formatDate(item.since.slice(0, 10))}</td>
                </tr>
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
