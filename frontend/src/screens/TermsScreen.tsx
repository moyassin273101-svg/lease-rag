// Contract terms (P-21, F-139): the administrator confirms or corrects the start and end dates,
// the Hijri dates and the annual rent that extraction read, one contract at a time, with the
// contract page beside the values. Shown only with contract:confirm_terms; the server checks the
// permission and every rule again ("Contract terms" in docs/design/frontend-api-needs.md).
import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { useSearchParams } from 'react-router'

import type { ApiResult } from '../api/client'
import { isContractId } from '../api/contracts'
import type { AdminPort, ContractTerms, Page, TermsQueueItem } from '../ports/admin'
import { AdminLoadStatus, DoneNotice, SampleBadge, failureText, useAdminData } from './admin/common'
import {
  NEEDS_REVIEW,
  PAGES_NOT_READY,
  PagePanel,
  TermsFields,
  checkDraft,
  draftFrom,
  firstPage,
  serverFieldErrors,
  type Draft,
  type DraftErrors,
} from './admin/terms'

const readQueue = (port: AdminPort, signal: AbortSignal): Promise<ApiResult<Page<TermsQueueItem>>> =>
  port.listTerms(null, signal)

const STATE_LABEL: Readonly<Record<TermsQueueItem['state'], string>> = {
  unconfirmed: 'بانتظار التأكيد',
  needs_review: NEEDS_REVIEW,
}

const REFUSED_FIELDS = 'رفض الخادم بعض القيم. راجع الحقول المشار إليها. لم يُحفظ شيء.'

export const CHANGED_TEXT =
  'تغيّر هذا العقد منذ فتحه. أُعيد تحميل القيم الحالية؛ راجعها ثم احفظ من جديد. لم يُرسل شيء.'

const SAVE_TEXTS = {
  invalid: 'رفض الخادم القيم: تحقق من الحقول، ومن سبب التعديل إن غيّرت قيمة مؤكدة.',
  notFound: 'العقد غير موجود أو لا تملك صلاحية الوصول إليه.',
  forbidden: 'لا تملك صلاحية تأكيد شروط العقود.',
  // 409: a stale version (another administrator confirmed, or the document was read again).
  conflict: CHANGED_TEXT,
}

interface OpenItem {
  readonly id: string
  readonly contractNumber: string | null
}

function TermsEditor({
  port,
  item,
  onSaved,
  onClose,
  onSessionEnded,
}: {
  readonly port: AdminPort
  /** From the queue, or from a link (`?contract=`): then the number comes from GET terms. */
  readonly item: OpenItem
  readonly onSaved: (message: string) => void
  readonly onClose: () => void
  readonly onSessionEnded: () => void
}) {
  const ids = useId()
  const [loaded, setLoaded] = useState<ApiResult<ContractTerms> | null>(null)
  const [round, setRound] = useState(0)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [errors, setErrors] = useState<DraftErrors>({})
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // The page shown beside the form: the first reading's page until one is chosen.
  const [page, setPage] = useState<number | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoaded(null)
    void port.getTerms(item.id, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'unauthorized') {
        onSessionEnded()
        return
      }
      setLoaded(result)
      if (result.kind === 'ok') {
        // Fresh values and a fresh version replace the form: after a 409 nothing typed before
        // is resent.
        setDraft(draftFrom(result.data))
        setErrors({})
      }
    })
    return () => {
      controller.abort()
    }
  }, [port, item.id, round, onSessionEnded])

  useEffect(() => {
    headingRef.current?.focus()
  }, [item.id])

  const terms = loaded?.kind === 'ok' ? loaded.data : null

  async function save(event: SyntheticEvent) {
    event.preventDefault()
    if (terms === null || draft === null || busy) {
      return
    }
    const checked = checkDraft(draft, terms.confirmed, terms.showroom)
    if ('errors' in checked) {
      setErrors(checked.errors)
      setProblem('راجع الحقول المشار إليها.')
      return
    }
    setErrors({})
    setProblem(null)
    setBusy(true)
    const result = await port.saveTerms(item.id, checked.terms, checked.reason, terms.version)
    setBusy(false)
    if (result.kind === 'ok') {
      onSaved(`حُفظت شروط العقد ${terms.contractNumber}.`)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else if (result.kind === 'conflict' && result.code === 'no_page_images') {
      // Not a stale form: reloading would not help, so nothing is reloaded or resent.
      setProblem(PAGES_NOT_READY)
    } else if (result.kind === 'invalid') {
      // Each code the server names gets its message beside its field; a code with no field on
      // this form (the version, the object as a whole) keeps the general message.
      const refused = serverFieldErrors(result.fields, {
        showroom: terms.showroom !== null,
        reason: terms.confirmed !== null,
      })
      setErrors(refused.errors)
      setProblem(
        Object.keys(refused.errors).length > 0 && refused.rest.length === 0
          ? REFUSED_FIELDS
          : failureText(result, SAVE_TEXTS),
      )
    } else {
      setProblem(failureText(result, SAVE_TEXTS))
      if (result.kind === 'conflict') {
        // Load the current values and version; never resend on our own.
        setRound((count) => count + 1)
      }
    }
  }

  return (
    <section className="terms__editor" aria-labelledby={`${ids}-title`}>
      <div className="panel__head">
        <h4 id={`${ids}-title`} ref={headingRef} tabIndex={-1} className="admin__subtitle">
          شروط العقد <bdi dir="ltr">{terms?.contractNumber ?? item.contractNumber ?? ''}</bdi>
        </h4>
        <button type="button" className="button" onClick={onClose}>
          إغلاق
        </button>
      </div>
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {loaded === null && (
        <p className="muted" role="status">
          جارٍ تحميل القيم…
        </p>
      )}
      {loaded !== null && loaded.kind !== 'ok' && (
        <p className="problem" role="alert">
          {failureText(loaded, SAVE_TEXTS)}
        </p>
      )}
      {terms !== null && draft !== null && (
        <div className="terms__layout">
          <form className="terms__form" noValidate onSubmit={(event) => void save(event)}>
            <TermsFields
              idPrefix={ids}
              terms={terms}
              draft={draft}
              errors={errors}
              withReason
              onShowPage={setPage}
              onChange={(change) => {
                setDraft((current) => (current === null ? current : { ...current, ...change }))
              }}
            />
            <button type="submit" className="button button--primary" disabled={busy}>
              {terms.confirmed === null ? 'تأكيد الشروط' : 'حفظ'}
            </button>
          </form>
          <PagePanel
            port={port}
            contractId={item.id}
            page={page ?? firstPage(terms)}
            onPage={setPage}
            pageCount={null}
            onSessionEnded={onSessionEnded}
          />
        </div>
      )}
    </section>
  )
}

/** The queue of contracts whose terms wait for an administrator, and the editor for one. */
export function TermsScreen({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data, reload } = useAdminData(readQueue, onSessionEnded)
  // A contract opened from the queue, or from the contract page's link (also a confirmed one:
  // the place to correct confirmed values, with a reason).
  const [params, setParams] = useSearchParams()
  const linked = params.get('contract')
  const [picked, setPicked] = useState<OpenItem | null>(null)
  const open: OpenItem | null =
    picked ?? (linked !== null && isContractId(linked) ? { id: linked, contractNumber: null } : null)

  function close() {
    setPicked(null)
    if (linked !== null) {
      setParams({}, { replace: true })
    }
  }
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)

  const ready = data.state === 'ready' ? data : null
  const items = ready?.data.items ?? []

  return (
    <section className="admin__panel" aria-labelledby="terms-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="terms-title" className="admin__subtitle">
          تأكيد التواريخ والأجرة
        </h3>
        <SampleBadge data={data} label="قائمة العقود بانتظار تأكيد الشروط" />
      </div>
      <p className="muted">عقود تنتظر تأكيد تاريخ البداية والنهاية والأجرة السنوية، عقدًا واحدًا في كل مرة.</p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة العقود بانتظار تأكيد الشروط" />
      {ready !== null && items.length === 0 && <p className="muted">لا توجد عقود بانتظار تأكيد الشروط.</p>}
      {ready !== null && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">العقود بانتظار تأكيد الشروط</caption>
            <thead>
              <tr>
                <th scope="col">رقم العقد</th>
                <th scope="col">المدينة</th>
                <th scope="col">الحالة</th>
                <th scope="col">الإجراء</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <bdi dir="ltr">{item.contractNumber}</bdi>
                  </td>
                  <td>{item.city.nameAr}</td>
                  <td>{STATE_LABEL[item.state]}</td>
                  <td>
                    <button
                      type="button"
                      className="button"
                      aria-label={`مراجعة شروط العقد ${item.contractNumber}`}
                      aria-pressed={open?.id === item.id}
                      onClick={() => {
                        setPicked(item)
                      }}
                    >
                      مراجعة
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ready !== null && open !== null && (
        <TermsEditor
          key={open.id}
          port={ready.port}
          item={open}
          onSessionEnded={onSessionEnded}
          onClose={close}
          onSaved={(message) => {
            close()
            setNoticeRound((count) => count + 1)
            setNotice(message)
            reload()
          }}
        />
      )}
    </section>
  )
}
