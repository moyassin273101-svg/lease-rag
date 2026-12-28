// The administrator's decision on uploads (P-23, permission contract:assign_city; "Deciding an
// upload" in docs/design/frontend-api-needs.md). The uploads that wait are listed; an uploaded
// version is shown beside the contract's confirmed values, with the pages of THE UPLOADED
// document from the upload's own image route, and is accepted or rejected here. A new contract or
// a renewal shows the pages of its uploaded document too, goes to the existing confirmation
// (which reads the upload by its ID and prefills from the server's answer), or is rejected here.
//
// A 409 never resends: the item is loaded again and the administrator decides again.
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Link } from 'react-router'

import {
  REJECT_REASONS,
  acceptUpload,
  fetchAdminUpload,
  fetchAdminUploads,
  fetchUploadPageImage,
  rejectUpload,
  type AdminUpload,
  type AdminUploadDetail,
  type AdminUploadsState,
  type RejectReason,
} from '../api/adminUploads'
import { TERMS_FIELDS, type Terms, type TermsField } from '../ports/admin'
import { formatDate, formatNumber } from '../utils/format'
import { ConfirmStep, DoneNotice, failureText, useFocusReturn } from './admin/common'
import { NOT_STATED, PagePanel, type PageSource } from './admin/terms'
import { KIND_LABELS, STATE_BADGES, STATE_LABELS, STATE_UNKNOWN } from './uploadTexts'

const FILTER_LABELS: Readonly<Record<AdminUploadsState, string>> = {
  awaiting_confirmation: 'بانتظار القرار (الأقدم أولًا)',
  all: 'كل الملفات (الأحدث أولًا)',
}

/** The reasons an administrator may give. The uploader never sees them. */
const REJECT_LABELS: Readonly<Record<RejectReason, string>> = {
  wrong_document: 'المستند ليس العقد المقصود',
  wrong_target: 'العقد المستهدف خطأ',
  wrong_kind: 'نوع الرفع خطأ',
  unreadable: 'المستند غير مقروء',
  superseded: 'اعتُمدت نسخة أحدث',
  other: 'سبب آخر',
}

/** Why an upload was rejected, in a few words for the administrator's list. An unknown code: no code shown. */
const REASON_LABELS: Readonly<Record<string, string>> = {
  not_a_pdf: 'ليس PDF',
  encrypted: 'محمي بكلمة مرور',
  too_many_pages: 'صفحات أكثر من الحد',
  too_large: 'أكبر من الحد',
  damaged: 'ملف تالف',
  malware: 'رُفض في الفحص الأمني',
  no_readable_text: 'لا نص مقروء',
  page_image_too_large: 'صورة صفحة أكبر من الحد',
  duplicate: 'موجود من قبل',
  rejected_by_admin: 'رفضه مسؤول النظام',
  try_again_later: 'تعذّرت المعالجة؛ الملف محفوظ',
  upload_again: 'تعذّرت المعالجة؛ يُرفع من جديد',
}

const FIELD_LABELS: Readonly<Record<TermsField, string>> = {
  start_date: 'تاريخ البداية (ميلادي)',
  end_date: 'تاريخ النهاية (ميلادي)',
  annual_rent: 'الأجرة السنوية (ريال)',
  start_hijri: 'تاريخ البداية (هجري)',
  end_hijri: 'تاريخ النهاية (هجري)',
}

const UPLOAD_LABELS = { title: 'صفحات المستند المرفوع', of: 'المستند المرفوع' }

const STALE_TEXT =
  'تغيّرت حالة هذا الملف منذ فتحه: قُرّر فيه، أو تغيّرت النسخة الحالية للعقد. أُعيد تحميله؛ راجعه ثم قرّر من جديد. لم يُرسل شيء آخر.'

/** 409 `no_page_images` on an accept: not a stale item, so nothing is reloaded and nothing resent. */
const UPLOAD_PAGES_NOT_READY =
  'صور صفحات المستند المرفوع غير جاهزة بعد، فلا يمكن قبول النسخة الآن. يجب أن يشغّل مسؤول إنشاء صور الصفحات ثم تعيد المحاولة. لم يُحفظ شيء.'

const GONE_TEXT = 'لم يعد هذا الملف متاحًا للقرار. حُدّثت القائمة.'

const day = (iso: string): string => formatDate(iso.slice(0, 10))

/** The confirmed value of one field as text, or the «not stated» mark; null when there is none. */
function confirmedValue(confirmed: Terms | null, field: TermsField): string | null {
  if (confirmed === null) {
    return null
  }
  switch (field) {
    case 'start_date':
      return confirmed.startDate
    case 'end_date':
      return confirmed.endNotStated ? NOT_STATED : confirmed.endDate
    case 'annual_rent':
      return confirmed.rentNotStated ? NOT_STATED : confirmed.annualRent === null ? null : String(confirmed.annualRent)
    case 'start_hijri':
      return confirmed.startHijri
    case 'end_hijri':
      return confirmed.endHijri
  }
}

/** True when both values exist and are not the same (the rent as a number: 48000 and 48000.00). */
function differs(field: TermsField, confirmed: string | null, read: string | null): boolean {
  if (confirmed === null || read === null) {
    return false
  }
  if (field === 'annual_rent' && confirmed !== NOT_STATED) {
    return Number(confirmed) !== Number(read)
  }
  return confirmed !== read
}

/** True while the upload can be decided here: it waits, and its document is loaded. */
function decidable(item: AdminUpload): boolean {
  return item.state === 'awaiting_confirmation' && item.document !== null
}

function StateCell({ item }: { readonly item: AdminUpload }) {
  return (
    <>
      <span className={STATE_BADGES[item.state] ?? 'badge'}>{STATE_LABELS[item.state] ?? STATE_UNKNOWN}</span>
      {item.state === 'rejected' && item.reasonCode !== null && REASON_LABELS[item.reasonCode] !== undefined && (
        <span className="table__secondary">{REASON_LABELS[item.reasonCode]}</span>
      )}
      {item.decision !== null && (
        <span className="table__secondary">
          القرار: <bdi>{item.decision.by.displayName}</bdi> · {day(item.decision.at)}
          {item.decision.reason !== null && Object.hasOwn(REJECT_LABELS, item.decision.reason) && (
            <> · {REJECT_LABELS[item.decision.reason as RejectReason]}</>
          )}
        </span>
      )}
    </>
  )
}

interface CompareProps {
  readonly detail: AdminUploadDetail
  readonly onShowPage: (page: number) => void
}

/** What the uploaded version reads, beside what is confirmed for the contract. */
function Compare({ detail, onShowPage }: CompareProps) {
  const readings = detail.readings
  const rows = TERMS_FIELDS.map((field) => {
    const confirmed = confirmedValue(detail.confirmed, field)
    const reading = readings?.[field] ?? null
    return { field, confirmed, reading, differs: differs(field, confirmed, reading?.value ?? null) }
  })
  const anyDiffers = rows.some((row) => row.differs)
  const showroom = detail.showroom
  return (
    <div className="terms__form">
      {readings === null && (
        <p className="notice" role="note">
          لم تُقرأ قيم من المستند المرفوع. قارن الصفحات بالقيم المؤكدة.
        </p>
      )}
      {anyDiffers && (
        <p className="notice" role="note">
          بعض ما قُرئ من النسخة المرفوعة يختلف عن القيم المؤكدة. إذا قُبلت النسخة فسيظهر العقد «يحتاج مراجعة» حتى تُؤكَّد
          شروطه من جديد.
        </p>
      )}
      <div className="table-scroll">
        <table className="table">
          <caption className="visually-hidden">القيم المؤكدة للعقد وما قُرئ من النسخة المرفوعة</caption>
          <thead>
            <tr>
              <th scope="col">القيمة</th>
              <th scope="col">المؤكد للعقد</th>
              <th scope="col">المقروء من النسخة المرفوعة</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ field, confirmed, reading, differs: unlike }) => (
              <tr key={field}>
                <th scope="row">{FIELD_LABELS[field]}</th>
                <td>{confirmed === null ? <span className="muted">لا قيمة مؤكدة</span> : <bdi dir="ltr">{confirmed}</bdi>}</td>
                <td>
                  {reading === null ? (
                    <span className="muted">لم يُقرأ</span>
                  ) : (
                    <>
                      <bdi dir="ltr">{reading.value}</bdi>
                      <span className="table__secondary">صفحة {formatNumber(reading.page)}</span>{' '}
                      <button
                        type="button"
                        className="button"
                        aria-label={`اعرض الصفحة ${formatNumber(reading.page)} لقيمة ${FIELD_LABELS[field]}`}
                        onClick={() => {
                          onShowPage(reading.page)
                        }}
                      >
                        اعرض الصفحة
                      </button>
                      {unlike && <span className="badge badge--down">يختلف عن المؤكد</span>}
                    </>
                  )}
                </td>
              </tr>
            ))}
            {showroom !== null && (
              <tr>
                <th scope="row">اسم المعرض</th>
                <td>{showroom.name === null ? <span className="muted">لا اسم مؤكد</span> : <bdi>{showroom.name}</bdi>}</td>
                <td>
                  {showroom.suggested === null ? (
                    <span className="muted">لا اقتراح</span>
                  ) : (
                    <>
                      <bdi>{showroom.suggested}</bdi>
                      <span className="table__secondary">مقترح من اسم الملف</span>
                    </>
                  )}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

type Opened =
  | { readonly state: 'loading' }
  /** `detail`: the single item of a version (readings and confirmed values); else the list item. */
  | { readonly state: 'ready'; readonly item: AdminUpload; readonly detail: AdminUploadDetail | null }
  | { readonly state: 'problem'; readonly text: string }

interface DecisionProps {
  readonly listed: AdminUpload
  readonly onDone: (message: string) => void
  /** True while a decision is on its way: the screen then lets no other upload be opened. */
  readonly onDeciding: (deciding: boolean) => void
  readonly onGone: () => void
  readonly onClose: () => void
  readonly onSessionEnded: () => void
}

/** One opened upload: what it is, what it reads, and the decision. */
function Decision({ listed, onDone, onDeciding, onGone, onClose, onSessionEnded }: DecisionProps) {
  const ids = useId()
  const headingRef = useRef<HTMLHeadingElement>(null)
  // A version needs its single item (the readings); a new contract or a renewal is shown from
  // the list item; of it only the page pictures shown are read.
  const [opened, setOpened] = useState<Opened>(
    listed.kind === 'version' ? { state: 'loading' } : { state: 'ready', item: listed, detail: null },
  )
  // Raised to read the single item again (after a 409, or by «إعادة التحميل»).
  const [round, setRound] = useState(listed.kind === 'version' ? 1 : 0)
  const [page, setPage] = useState(1)
  const [reason, setReason] = useState<RejectReason | ''>('')
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  useLayoutEffect(() => {
    headingRef.current?.focus()
  }, [])

  // The answer of a decision closes THIS panel: while it is on its way the screen opens no
  // other upload, so an answer never lands on a panel that was opened after it was sent.
  useEffect(() => {
    onDeciding(busy)
    return () => {
      onDeciding(false)
    }
  }, [busy, onDeciding])

  useEffect(() => {
    if (round === 0) {
      return
    }
    const controller = new AbortController()
    void fetchAdminUpload(listed.id, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        setOpened({ state: 'ready', item: result.data, detail: result.data.kind === 'version' ? result.data : null })
        // The page of the first value read, in the order of the table.
        const first = TERMS_FIELDS.map((field) => result.data.readings?.[field] ?? null).find((reading) => reading !== null)
        setPage(first?.page ?? 1)
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else if (result.kind === 'notFound') {
        setOpened({ state: 'problem', text: GONE_TEXT })
        onGone()
      } else {
        setOpened({
          state: 'problem',
          text: failureText(result, { forbidden: 'لا تملك صلاحية القرار في الملفات المرفوعة.' }),
        })
      }
    })
    return () => {
      controller.abort()
    }
  }, [listed.id, round, onGone, onSessionEnded])

  const source = useCallback<PageSource>((n, signal) => fetchUploadPageImage(listed.id, n, signal), [listed.id])

  const item = opened.state === 'ready' ? opened.item : null
  const detail = opened.state === 'ready' ? opened.detail : null
  const waits = item !== null && decidable(item)
  // A waiting version below the current one can no longer be accepted (409): reject only.
  const lower =
    item !== null && item.kind === 'version' && item.document !== null && item.currentVersion !== null
      ? item.document.version <= item.currentVersion
      : false
  const pagesReady = item?.document?.hasPageImages === true
  const shownReason: RejectReason | '' = reason !== '' ? reason : lower ? 'superseded' : ''

  /** What every refusal of accept and reject has in common. True when it was handled here. */
  function refused(result: Exclude<Awaited<ReturnType<typeof acceptUpload>>, { kind: 'ok' }>): void {
    setBusy(false)
    setConfirming(false)
    if (result.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    if (result.kind === 'conflict' && result.code === 'no_page_images') {
      setProblem(UPLOAD_PAGES_NOT_READY)
      return
    }
    if (result.kind === 'conflict') {
      // The item as it is now; the administrator decides again. Nothing is sent on our own.
      setProblem(STALE_TEXT)
      setOpened({ state: 'loading' })
      setRound((count) => count + 1)
      return
    }
    if (result.kind === 'notFound') {
      setProblem(GONE_TEXT)
      onGone()
      return
    }
    setProblem(
      failureText(result, {
        forbidden: 'لا تملك صلاحية القرار في الملفات المرفوعة.',
        invalid: 'رفض الخادم الطلب. لم يُحفظ شيء.',
      }),
    )
  }

  async function accept() {
    if (item === null || item.currentVersion === null || item.document === null || busy) {
      return
    }
    setBusy(true)
    setProblem(null)
    // The current version as shown: if it moved, the server refuses (409) and nothing is resent.
    const result = await acceptUpload(item.id, item.currentVersion)
    if (result.kind === 'ok') {
      onDone(
        `قُبلت النسخة ${formatNumber(item.document.version)}${
          item.target === null ? '' : ` للعقد ${item.target.contractNumber}`
        } وصارت النسخة الحالية.`,
      )
      return
    }
    refused(result)
  }

  async function reject() {
    if (item === null || shownReason === '' || busy) {
      return
    }
    setBusy(true)
    setProblem(null)
    const result = await rejectUpload(item.id, shownReason)
    if (result.kind === 'ok') {
      onDone('رُفض الملف. يرى الرافع أنه رُفض من مسؤول النظام فقط، ويمكنه رفعه من جديد.')
      return
    }
    refused(result)
  }

  // The upload's ID only: the confirmation reads the city and the target from the server.
  const pendingLink =
    item !== null && item.kind !== 'version' && item.contractId !== null
      ? `/admin/pending?${new URLSearchParams({ upload: item.id }).toString()}`
      : null

  return (
    <section className="terms__editor" aria-labelledby={`${ids}-title`} aria-busy={opened.state === 'loading'}>
      <div className="panel__head">
        <h4 id={`${ids}-title`} ref={headingRef} tabIndex={-1} className="admin__subtitle">
          القرار في ملف مرفوع: {KIND_LABELS[listed.kind]}
        </h4>
        <button type="button" className="button" disabled={busy} onClick={onClose}>
          إغلاق
        </button>
      </div>
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {opened.state === 'loading' && (
        <p className="muted" role="status">
          جارٍ تحميل الملف المرفوع…
        </p>
      )}
      {opened.state === 'problem' && (
        <p className="problem" role="alert">
          {opened.text}
        </p>
      )}
      {item !== null && (
        <>
          <dl className="fields">
            <dt>الرافع</dt>
            <dd>
              <bdi>{item.uploader.displayName}</bdi> · {day(item.createdAt)}
            </dd>
            <dt>{item.kind === 'new' ? 'المدينة المقترحة' : 'مدينة العقد المستهدف'}</dt>
            <dd>{item.city.nameAr}</dd>
            {item.target !== null && (
              <>
                <dt>العقد المستهدف</dt>
                <dd>
                  <Link to={`/contracts/${item.target.contractId}`} dir="ltr">
                    {item.target.contractNumber}
                  </Link>
                </dd>
              </>
            )}
            {item.document !== null && (
              <>
                <dt>المستند المرفوع</dt>
                <dd>
                  {item.kind === 'version' && <>النسخة {formatNumber(item.document.version)} · </>}
                  {formatNumber(item.document.pageCount)} صفحة
                  {item.kind === 'version' && item.currentVersion !== null && (
                    <> · النسخة الحالية للعقد: {formatNumber(item.currentVersion)}</>
                  )}
                </dd>
              </>
            )}
            <dt>الحالة</dt>
            <dd>
              <StateCell item={item} />
            </dd>
          </dl>

          {!waits && (
            <p className="notice" role="note">
              {item.state === 'awaiting_confirmation'
                ? 'لم يُحمَّل المستند بعد، فلا قرار فيه الآن.'
                : 'هذا الملف لا ينتظر قرارًا.'}
            </p>
          )}

          {item.kind === 'version' && detail !== null && item.document !== null && (
            <div className="terms__layout">
              <Compare detail={detail} onShowPage={setPage} />
              <PagePanel
                key={`${item.id}-${String(round)}`}
                source={source}
                labels={UPLOAD_LABELS}
                page={page}
                onPage={setPage}
                pageCount={item.document.pageCount}
                onSessionEnded={onSessionEnded}
              />
            </div>
          )}

          {item.kind !== 'version' && item.document !== null && (
            <div className="terms__layout">
              <div className="terms__form">
                <p className="muted">
                  {item.document.hasPageImages
                    ? 'صفحات المستند المرفوع معروضة هنا لتراه قبل القرار.'
                    : 'صور صفحات المستند المرفوع غير جاهزة بعد، فلا يمكن عرضه هنا الآن.'}
                </p>
                {waits && (
                  <p className="muted">
                    {item.kind === 'new'
                      ? 'العقد الجديد يُؤكَّد من قائمة «العقود بانتظار المدينة»: المدينة معبأة مما اختاره الرافع، ويمكنك تغييرها.'
                      : 'التجديد يُؤكَّد من قائمة «العقود بانتظار المدينة»: المدينة والعقد المجدَّد معبآن مما اختاره الرافع، ويمكنك تغييرهما.'}{' '}
                    {pendingLink !== null && <Link to={pendingLink}>متابعة إلى تأكيد العقد</Link>}
                  </p>
                )}
              </div>
              {/* The uploaded document from the upload's own image route. Only the page shown is
                  asked for: each picture served is audited. */}
              {item.document.hasPageImages && (
              <PagePanel
                key={item.id}
                source={source}
                labels={UPLOAD_LABELS}
                page={page}
                onPage={setPage}
                pageCount={item.document.pageCount}
                onSessionEnded={onSessionEnded}
              />
              )}
            </div>
          )}

          {waits && item.kind === 'version' && lower && (
            <p className="notice" role="note">
              اعتُمدت للعقد نسخة ليست أقدم من هذه، فلا يمكن قبول هذه النسخة. يمكن رفضها فقط.
            </p>
          )}
          {waits && item.kind === 'version' && !lower && !pagesReady && (
            <p className="notice" role="note">
              {UPLOAD_PAGES_NOT_READY}
            </p>
          )}

          {waits && !confirming && (
            <div className="row-actions">
              {item.kind === 'version' && !lower && pagesReady && (
                <button type="button" className="button button--primary" disabled={busy} onClick={() => void accept()}>
                  قبول النسخة واعتمادها نسخة حالية
                </button>
              )}
              {item.kind === 'version' && (
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => {
                    setProblem(null)
                    setOpened({ state: 'loading' })
                    setRound((count) => count + 1)
                  }}
                >
                  إعادة التحميل
                </button>
              )}
              <label className="form__label" htmlFor={`${ids}-reason`}>
                سبب الرفض
              </label>
              <select
                id={`${ids}-reason`}
                className="select"
                value={shownReason}
                disabled={busy}
                onChange={(event) => {
                  setReason(event.target.value as RejectReason | '')
                  setProblem(null)
                }}
              >
                <option value="">اختر سببًا…</option>
                {REJECT_REASONS.map((code) => (
                  <option key={code} value={code}>
                    {REJECT_LABELS[code]}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="button button--danger"
                disabled={busy}
                onClick={() => {
                  if (shownReason === '') {
                    setProblem('اختر سبب الرفض.')
                    return
                  }
                  setProblem(null)
                  setConfirming(true)
                }}
              >
                رفض الملف
              </button>
            </div>
          )}
          {waits && confirming && shownReason !== '' && (
            <ConfirmStep
              question={`رفض هذا الملف بسبب «${REJECT_LABELS[shownReason]}»؟ يرى الرافع أنه رُفض من مسؤول النظام فقط، دون السبب، ويمكنه رفع الملف من جديد.`}
              confirmLabel="تأكيد الرفض"
              onConfirm={() => void reject()}
              onCancel={() => {
                setConfirming(false)
              }}
            />
          )}
          <p role="status" className="muted">
            {busy ? 'جارٍ إرسال القرار…' : ''}
          </p>
        </>
      )}
    </section>
  )
}

type Load =
  | { readonly state: 'loading' }
  | { readonly state: 'ready' }
  | { readonly state: 'denied' }
  | { readonly state: 'limited' }
  | { readonly state: 'error'; readonly requestId: string | null }

/** The uploads that wait for the administrator, or every upload. */
export function AdminUploadsScreen({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const filterId = useId()
  const [filter, setFilter] = useState<AdminUploadsState>('awaiting_confirmation')
  // Raised to read the list again with the same filter (after a decision, or a 404).
  const [listRound, setListRound] = useState(0)
  const [items, setItems] = useState<readonly AdminUpload[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  const [openedId, setOpenedId] = useState<string | null>(null)
  // A decision is on its way: no other upload is opened and the list is not changed under it.
  const [deciding, setDeciding] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)
  // Raised by every new listing and when the screen is removed: an older answer is dropped.
  const round = useRef(0)
  const more = useRef<AbortController | null>(null)
  const { container, remember, forget } = useFocusReturn<HTMLTableSectionElement>(openedId === null)

  useEffect(() => {
    const controller = new AbortController()
    round.current += 1
    void fetchAdminUploads(filter, null, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      switch (result.kind) {
        case 'ok':
          setItems(result.data.items)
          setCursor(result.data.nextCursor)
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
        default:
          setLoad({ state: 'error', requestId: result.kind === 'error' ? (result.requestId ?? null) : null })
      }
    })
    return () => {
      controller.abort()
      round.current += 1
      more.current?.abort()
    }
  }, [filter, listRound, onSessionEnded])

  function relist() {
    setItems([])
    setCursor(null)
    setMoreProblem(null)
    setLoadingMore(false)
    setLoad({ state: 'loading' })
    setListRound((count) => count + 1)
  }

  const gone = useCallback(() => {
    // The list no longer holds what was opened: read it again; the message stays in the panel.
    setListRound((count) => count + 1)
  }, [])

  function done(message: string) {
    // The row leaves with the list: focus goes to the outcome, not back to its button.
    forget()
    setOpenedId(null)
    setNotice(message)
    setNoticeRound((count) => count + 1)
    relist()
  }

  async function loadMore() {
    if (cursor === null || loadingMore) {
      return
    }
    const mine = round.current
    const controller = new AbortController()
    more.current = controller
    setLoadingMore(true)
    setMoreProblem(null)
    // The cursor belongs to the filter it came with.
    const result = await fetchAdminUploads(filter, cursor, controller.signal)
    if (mine !== round.current) {
      return
    }
    setLoadingMore(false)
    if (result.kind === 'ok') {
      setItems((shown) => {
        const known = new Set(shown.map((item) => item.id))
        return [...shown, ...result.data.items.filter((item) => !known.has(item.id))]
      })
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else if (result.kind === 'limited') {
      setMoreProblem('حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.')
    } else {
      setMoreProblem('تعذّر تحميل المزيد.')
    }
  }

  const ready = load.state === 'ready'
  const opened = items.find((item) => item.id === openedId) ?? null

  return (
    <section className="admin__panel" aria-labelledby="admin-uploads-title" aria-busy={load.state === 'loading'}>
      <h3 id="admin-uploads-title" className="admin__subtitle">
        الملفات المرفوعة
      </h3>
      <p className="muted">
        لا يظهر شيء مما يأتي به ملف مرفوع للقرّاء قبل القرار. النسخة الجديدة تُقبل أو تُرفض هنا؛ العقد الجديد والتجديد
        يُؤكَّدان من قائمة «العقود بانتظار المدينة».
      </p>
      <div className="filters">
        <label className="field" htmlFor={filterId}>
          <span>المعروض</span>
          <select
            id={filterId}
            className="select"
            value={filter}
            disabled={deciding}
            onChange={(event) => {
              setOpenedId(null)
              setItems([])
              setCursor(null)
              setMoreProblem(null)
              // A «more» request of the old list is dropped unanswered: its flag goes with it.
              setLoadingMore(false)
              setLoad({ state: 'loading' })
              setFilter(event.target.value === 'all' ? 'all' : 'awaiting_confirmation')
            }}
          >
            {(Object.keys(FILTER_LABELS) as AdminUploadsState[]).map((state) => (
              <option key={state} value={state}>
                {FILTER_LABELS[state]}
              </option>
            ))}
          </select>
        </label>
      </div>
      <DoneNotice message={notice} round={noticeRound} />
      <p role="status" className="muted">
        {ready ? `عدد الملفات المعروضة: ${formatNumber(items.length)}` : ''}
      </p>
      {load.state === 'loading' && <p className="muted">جارٍ التحميل…</p>}
      {load.state === 'denied' && (
        <p className="problem" role="alert">
          لا تملك صلاحية القرار في الملفات المرفوعة.
        </p>
      )}
      {load.state === 'limited' && (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا ثم أعد تحميل الصفحة.
        </p>
      )}
      {load.state === 'error' && (
        <div className="problem" role="alert">
          <p>تعذّر تحميل الملفات المرفوعة.</p>
          {load.requestId !== null && (
            <p>
              رقم الطلب: <code dir="ltr">{load.requestId}</code>
            </p>
          )}
        </div>
      )}
      {ready && items.length === 0 && (
        <p className="muted">{filter === 'all' ? 'لا توجد ملفات مرفوعة.' : 'لا توجد ملفات بانتظار القرار.'}</p>
      )}
      {ready && items.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">الملفات المرفوعة والقرار فيها</caption>
            <thead>
              <tr>
                <th scope="col">تاريخ الرفع</th>
                <th scope="col">الرافع</th>
                <th scope="col">النوع</th>
                <th scope="col">المدينة</th>
                <th scope="col">العقد المستهدف</th>
                <th scope="col">اسم المعرض المقترح</th>
                <th scope="col">الحالة</th>
                <th scope="col">القرار</th>
              </tr>
            </thead>
            <tbody ref={container}>
              {items.map((item, index) => (
                <tr key={item.id}>
                  <td>{day(item.createdAt)}</td>
                  <td>
                    <bdi>{item.uploader.displayName}</bdi>
                  </td>
                  <td>{KIND_LABELS[item.kind]}</td>
                  <td>{item.city.nameAr}</td>
                  <td className="table__code">
                    {item.target === null ? '—' : <bdi dir="ltr">{item.target.contractNumber}</bdi>}
                  </td>
                  <td>
                    {item.showroomSuggested === null ? (
                      '—'
                    ) : (
                      <bdi className="showroom-name">{item.showroomSuggested}</bdi>
                    )}
                  </td>
                  <td>
                    <StateCell item={item} />
                  </td>
                  <td>
                    {decidable(item) ? (
                      <button
                        type="button"
                        className="button"
                        // Begins with the visible text (WCAG 2.5.3), then says which upload.
                        aria-label={`فتح للقرار: الملف ${formatNumber(index + 1)}، ${KIND_LABELS[item.kind]} من ${item.uploader.displayName}`}
                        aria-expanded={openedId === item.id}
                        disabled={deciding}
                        onClick={(event) => {
                          remember(event)
                          setNotice(null)
                          setOpenedId(item.id)
                        }}
                      >
                        فتح للقرار
                      </button>
                    ) : (
                      <span className="muted">
                        {item.state === 'awaiting_confirmation' ? 'لم يُحمَّل المستند بعد' : 'لا قرار مطلوب'}
                      </span>
                    )}
                  </td>
                </tr>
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
      {opened !== null && (
        <Decision
          key={opened.id}
          listed={opened}
          onDone={done}
          onDeciding={setDeciding}
          onGone={gone}
          onClose={() => {
            setOpenedId(null)
          }}
          onSessionEnded={onSessionEnded}
        />
      )}
    </section>
  )
}
