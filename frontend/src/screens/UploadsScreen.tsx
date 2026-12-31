import { useEffect, useId, useRef, useState, type SyntheticEvent } from 'react'
import { Link } from 'react-router'

import { fetchActiveCities } from '../api/cities'
import type { ApiResult } from '../api/client'
import { CONTRACTS_Q_MAX, fetchContracts, type Contract } from '../api/contracts'
import type { City, Me } from '../api/session'
import {
  POLL_FIRST_MS,
  POLL_MAX_MS,
  UPLOAD_KINDS,
  UPLOAD_MAX_BYTES,
  beginsAsPdf,
  fetchUploads,
  isMoving,
  postUpload,
  type UploadField,
  type UploadItem,
  type UploadKind,
  type UploadOutcome,
  type UploadsPage,
} from '../api/uploads'
import { uploadsIntoAnyCity } from '../auth/permissions'
import { formatDate, formatNumber } from '../utils/format'
import { KIND_LABELS, STATE_BADGES, STATE_LABELS, STATE_UNKNOWN } from './uploadTexts'

/** What the uploader can do about a rejection. An unknown code gets the generic text, never the code. */
const REASON_TEXTS: Readonly<Record<string, string>> = {
  not_a_pdf: 'الملف ليس PDF.',
  encrypted: 'الملف محمي بكلمة مرور. ارفع نسخة غير محمية.',
  too_many_pages: 'عدد صفحات الملف أكبر من الحد المسموح.',
  too_large: 'حجم الملف أكبر من الحد المسموح.',
  damaged: 'الملف تالف ولا يمكن قراءته. ارفع نسخة سليمة.',
  malware: 'رُفض الملف في الفحص الأمني.',
  no_readable_text: 'لم يُستخرج من الملف نص مقروء. ارفع نسخة أوضح.',
  // The same file will fail again: the user is told what to change.
  page_image_too_large: 'صورة إحدى الصفحات أكبر من الحد المسموح. امسح المستند من جديد بدقة أقل أو بمقاس صفحة أصغر ثم ارفعه.',
  duplicate: 'هذا الملف موجود في النظام من قبل.',
  // The administrator's reason and name are never shown; the same file may be uploaded again.
  rejected_by_admin: 'رفضه مسؤول النظام. يمكن رفع الملف من جديد بالاختيار الصحيح.',
  // Not the file's fault: an administrator runs it again; the user is not asked to upload again.
  try_again_later: 'تعذّرت المعالجة لسبب لا يتعلق بالملف. لا تُعد رفعه؛ سيعيد مسؤول النظام تشغيله.',
  // Not the file's fault either, but the file is no longer held: here the user is asked for it.
  upload_again: 'تعذّرت المعالجة لسبب لا يتعلق بالملف، ولم يعد الملف محفوظًا. ارفعه من جديد؛ لا يُحتسب ذلك من حدّك اليومي.',
}

const REASON_UNKNOWN = 'رُفض الملف.'

const PAGE_SIZE = 20

function pauseText(seconds: number | null): string {
  if (seconds === null) {
    return 'حاول مرة أخرى لاحقًا.'
  }
  return seconds < 120
    ? `حاول مرة أخرى بعد ${formatNumber(seconds)} ثانية.`
    : `حاول مرة أخرى بعد ${formatNumber(Math.ceil(seconds / 60))} دقيقة.`
}

const FIELD_TEXTS: Readonly<Record<UploadField, string>> = {
  file: 'رفض الخادم الملف.',
  kind: 'رفض الخادم نوع الرفع.',
  city_id: 'رفض الخادم المدينة.',
  contract_id: 'رفض الخادم العقد المستهدف.',
}

interface Problem {
  readonly text: string
  readonly requestId?: string
}

/** The message for a refused upload. Nothing of the file or of what was typed is repeated. */
function refusal(outcome: Exclude<UploadOutcome, { kind: 'accepted' | 'existing' | 'unauthorized' }>, kind: UploadKind): Problem {
  switch (outcome.kind) {
    case 'forbidden':
      return { text: 'لا تملك صلاحية رفع العقود.' }
    case 'notFound':
      return {
        text:
          kind === 'new'
            ? 'لا يمكن الرفع إلى هذه المدينة. لم يُحفظ شيء.'
            : 'لا يمكن الرفع إلى هذا العقد: غير موجود، أو خارج المدن التي ترفع إليها، أو غير مؤكد، أو مخفي. لم يُحفظ شيء.',
      }
    case 'tooLarge':
      return { text: 'الملف أكبر من ٢٠ ميغابايت. لم يُحفظ شيء.' }
    case 'notPdf':
      return { text: 'الملف ليس PDF. لم يُحفظ شيء.' }
    case 'limited':
      return { text: `وصلت إلى أحد حدود الرفع، ولم يُحفظ شيء. ${pauseText(outcome.retryAfter)}` }
    case 'timeout':
      return { text: 'لم يصل الملف كاملًا في الوقت المسموح، ولم يُحفظ شيء. حاول مرة أخرى.' }
    case 'invalid':
      return {
        text:
          outcome.fields.length === 0
            ? 'رفض الخادم الطلب. لم يُحفظ شيء.'
            : `${outcome.fields.map((field) => FIELD_TEXTS[field]).join(' ')} لم يُحفظ شيء.`,
      }
    case 'error':
      return outcome.requestId === undefined
        ? { text: 'تعذّر رفع الملف. حاول مرة أخرى.' }
        : { text: 'تعذّر رفع الملف. حاول مرة أخرى.', requestId: outcome.requestId }
  }
}

type TargetSearch =
  | { readonly state: 'idle' }
  | { readonly state: 'searching' }
  | { readonly state: 'ready'; readonly items: readonly Contract[]; readonly cursor: string | null; readonly q: string }
  | { readonly state: 'problem'; readonly text: string }

/**
 * A contract that already has a renewal cannot be renewed again: for a renewal it is shown but
 * cannot be chosen. A convenience of the display only; the server decides.
 */
function renewedAlready(kind: UploadKind, contract: Contract): boolean {
  // A confirmed renewal that starts later leaves the status as it is (bulk-import-design.md, 5.0).
  return kind === 'renewal' && (contract.status === 'renewed' || contract.renewedBy !== null)
}

interface TargetPickerProps {
  readonly kind: UploadKind
  readonly disabled: boolean
  readonly target: Contract | null
  readonly onTarget: (target: Contract | null) => void
  readonly onSessionEnded: () => void
}

/**
 * The target of a new version or a renewal: `GET /api/contracts?scope=upload_target&q=…`. The
 * server returns only contracts the caller may upload to; this list filters nothing.
 */
function TargetPicker({ kind, disabled, target, onTarget, onSessionEnded }: TargetPickerProps) {
  const ids = useId()
  const [text, setText] = useState('')
  const [search, setSearch] = useState<TargetSearch>({ state: 'idle' })
  const pending = useRef<AbortController | null>(null)

  useEffect(
    () => () => {
      pending.current?.abort()
    },
    [],
  )

  async function run(q: string, cursor: string | null, shown: readonly Contract[]) {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    setSearch({ state: 'searching' })
    const result = await fetchContracts(cursor, controller.signal, { scope: 'upload_target', q })
    if (controller.signal.aborted) {
      return
    }
    switch (result.kind) {
      case 'ok':
        setSearch({ state: 'ready', items: [...shown, ...result.data.items], cursor: result.data.nextCursor, q })
        break
      case 'unauthorized':
        onSessionEnded()
        break
      case 'forbidden':
        setSearch({ state: 'problem', text: 'لا تملك صلاحية رفع العقود.' })
        break
      case 'limited':
        setSearch({ state: 'problem', text: 'حاولت كثيرًا، انتظر قليلًا ثم أعد البحث.' })
        break
      case 'invalid':
        setSearch({ state: 'problem', text: 'عبارة البحث غير صالحة.' })
        break
      default:
        setSearch({ state: 'problem', text: 'تعذّر البحث عن العقد.' })
    }
  }

  function start() {
    const q = text.trim().slice(0, CONTRACTS_Q_MAX)
    if (q === '') {
      setSearch({ state: 'problem', text: 'اكتب رقم العقد أو اسم المعرض ثم ابحث.' })
      return
    }
    onTarget(null)
    void run(q, null, [])
  }

  return (
    <fieldset className="checks upload__target" disabled={disabled}>
      <legend>العقد المستهدف</legend>
      <label className="field" htmlFor={`${ids}-q`}>
        <span>رقم العقد أو اسم المعرض</span>
        <input
          id={`${ids}-q`}
          className="form__input"
          type="search"
          autoComplete="off"
          maxLength={CONTRACTS_Q_MAX}
          value={text}
          onChange={(event) => {
            setText(event.target.value.slice(0, CONTRACTS_Q_MAX))
          }}
          onKeyDown={(event) => {
            // Enter searches; it must not send the upload form around this field.
            if (event.key === 'Enter') {
              event.preventDefault()
              start()
            }
          }}
        />
      </label>
      <button type="button" className="button" disabled={search.state === 'searching'} onClick={start}>
        بحث عن العقد
      </button>
      <p role="status" className="muted">
        {search.state === 'searching'
          ? 'جارٍ البحث…'
          : search.state === 'ready' && search.items.length === 0
            ? 'لا يوجد عقد مطابق يمكنك الرفع إليه.'
            : ''}
      </p>
      {search.state === 'problem' && (
        <p className="problem" role="alert">
          {search.text}
        </p>
      )}
      {search.state === 'ready' && search.items.length > 0 && (
        <ul className="upload__targets" aria-label="العقود المطابقة">
          {search.items.map((contract) => (
            <li key={contract.id}>
              <label className="checks__item">
                <input
                  type="radio"
                  name={`${ids}-target`}
                  checked={target?.id === contract.id}
                  disabled={renewedAlready(kind, contract)}
                  onChange={() => {
                    onTarget(contract)
                  }}
                />{' '}
                <bdi dir="ltr" className="table__code">
                  {contract.contractNumber}
                </bdi>
                {contract.showroomName !== null && (
                  <>
                    {' — '}
                    <bdi className="showroom-name">{contract.showroomName}</bdi>
                  </>
                )}
                {' — '}
                {contract.city.nameAr}
                {renewedAlready(kind, contract) && (
                  <>
                    {' — '}
                    <span className="badge">مجدد من قبل</span>
                  </>
                )}
              </label>
            </li>
          ))}
        </ul>
      )}
      {search.state === 'ready' && search.cursor !== null && (
        <button
          type="button"
          className="button"
          onClick={() => void run(search.q, search.cursor, search.items)}
        >
          عرض المزيد من العقود
        </button>
      )}
    </fieldset>
  )
}

/** Read through a function: the compiler does not know that a signal ends while the code waits. */
function ended(signal: AbortSignal): boolean {
  return signal.aborted
}

interface UploadFormProps {
  /** The cities a new contract may be uploaded into, as the server reported them. */
  readonly cities: readonly City[]
  readonly onUploaded: (item: UploadItem) => void
  readonly onSessionEnded: () => void
}

function UploadForm({ cities, onUploaded, onSessionEnded }: UploadFormProps) {
  const ids = useId()
  const [kind, setKind] = useState<UploadKind>('new')
  const [cityId, setCityId] = useState('')
  const [target, setTarget] = useState<Contract | null>(null)
  const [file, setFile] = useState<File | null>(null)
  // Raised after an accepted upload: the file field is made again, empty.
  const [fileRound, setFileRound] = useState(0)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const sending = useRef<AbortController | null>(null)

  useEffect(
    () => () => {
      sending.current?.abort()
    },
    [],
  )

  // A user with no city can upload no new contract; a version or renewal uses the target's city.
  const kinds = cities.length === 0 ? UPLOAD_KINDS.filter((item) => item !== 'new') : UPLOAD_KINDS
  const shownKind = kinds.includes(kind) ? kind : 'version'

  async function submit(event: SyntheticEvent) {
    event.preventDefault()
    if (busy) {
      return
    }
    setNotice(null)
    if (file === null) {
      setProblem({ text: 'اختر ملف PDF.' })
      return
    }
    if (file.size === 0) {
      setProblem({ text: 'الملف فارغ.' })
      return
    }
    if (file.size > UPLOAD_MAX_BYTES) {
      setProblem({ text: 'الملف أكبر من ٢٠ ميغابايت.' })
      return
    }
    if (shownKind === 'new' && !cities.some((city) => city.id === cityId)) {
      setProblem({ text: 'اختر المدينة.' })
      return
    }
    if (shownKind !== 'new' && target === null) {
      setProblem({ text: 'ابحث عن العقد المستهدف واختره.' })
      return
    }
    setBusy(true)
    setProblem(null)
    // Made before the file is read: a form removed meanwhile sends nothing afterwards.
    const controller = new AbortController()
    sending.current = controller
    // Saves a request that would be refused; the server checks the file again.
    const isPdf = await beginsAsPdf(file)
    if (sending.current !== controller || ended(controller.signal)) {
      return
    }
    if (!isPdf) {
      setBusy(false)
      setProblem({ text: 'الملف ليس PDF.' })
      return
    }
    const outcome = await postUpload(
      shownKind === 'new'
        ? { kind: 'new', file, cityId }
        : { kind: shownKind, file, contractId: target?.id ?? '' },
      controller.signal,
    )
    if (controller.signal.aborted) {
      return
    }
    setBusy(false)
    if (outcome.kind === 'unauthorized') {
      onSessionEnded()
      return
    }
    if (outcome.kind === 'accepted' || outcome.kind === 'existing') {
      setNotice(
        outcome.kind === 'accepted'
          ? 'استُلم الملف وهو في الانتظار. تظهر حالته في القائمة أدناه.'
          : 'سبق أن رفعت هذا الملف للغرض نفسه، فلم يُحفظ شيء جديد. حالته في القائمة أدناه.',
      )
      setFile(null)
      setFileRound((count) => count + 1)
      onUploaded(outcome.upload)
      return
    }
    setProblem(refusal(outcome, shownKind))
  }

  return (
    <form className="admin__form upload__form" noValidate aria-label="رفع عقد" onSubmit={(event) => void submit(event)}>
      <fieldset className="checks" disabled={busy}>
        <legend>نوع الرفع</legend>
        {kinds.map((item) => (
          <label key={item} className="checks__item">
            <input
              type="radio"
              name={`${ids}-kind`}
              checked={shownKind === item}
              onChange={() => {
                setKind(item)
                if (item === 'new') {
                  // The picker leaves the form and its choice with it: a target that is no
                  // longer shown is never sent when the picker comes back.
                  setTarget(null)
                }
                if (target !== null && renewedAlready(item, target)) {
                  // Chosen for a new version; as a renewal it cannot be chosen.
                  setTarget(null)
                }
                setProblem(null)
              }}
            />{' '}
            {KIND_LABELS[item]}
          </label>
        ))}
      </fieldset>
      {shownKind === 'new' ? (
        <label className="field" htmlFor={`${ids}-city`}>
          <span>المدينة</span>
          <select
            id={`${ids}-city`}
            className="select"
            value={cityId}
            disabled={busy}
            onChange={(event) => {
              setCityId(event.target.value)
            }}
          >
            <option value="">اختر المدينة</option>
            {cities.map((city) => (
              <option key={city.id} value={city.id}>
                {city.nameAr}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <TargetPicker kind={shownKind} disabled={busy} target={target} onTarget={setTarget} onSessionEnded={onSessionEnded} />
      )}
      <label className="field" htmlFor={`${ids}-file`}>
        <span>ملف العقد (PDF، حتى ٢٠ ميغابايت)</span>
        <input
          key={fileRound}
          id={`${ids}-file`}
          className="form__input"
          type="file"
          accept="application/pdf,.pdf"
          disabled={busy}
          aria-describedby={`${ids}-file-hint`}
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null)
            setProblem(null)
          }}
        />
      </label>
      <p id={`${ids}-file-hint`} className="muted form__hint">
        ملف واحد في كل مرة. يُستخدم اسم الملف لاقتراح اسم المعرض فقط. المدينة اقتراح حتى يؤكدها مسؤول
        النظام.
      </p>
      <button type="submit" className="button button--primary" disabled={busy}>
        رفع الملف
      </button>
      <p role="status" className={notice === null ? 'muted' : 'notice'}>
        {busy ? 'جارٍ رفع الملف…' : (notice ?? '')}
      </p>
      {problem !== null && (
        <div className="problem" role="alert">
          <p>{problem.text}</p>
          {problem.requestId !== undefined && (
            <p>
              رقم الطلب: <code dir="ltr">{problem.requestId}</code>
            </p>
          )}
        </div>
      )}
    </form>
  )
}

function StateCell({ item }: { readonly item: UploadItem }) {
  const label = STATE_LABELS[item.state] ?? STATE_UNKNOWN
  return (
    <>
      <span className={STATE_BADGES[item.state] ?? 'badge'}>{label}</span>
      {item.state === 'rejected' && (
        <>
          {' '}
          <span>{(item.reasonCode !== null ? REASON_TEXTS[item.reasonCode] : undefined) ?? REASON_UNKNOWN}</span>
        </>
      )}
    </>
  )
}

type Load =
  | { readonly state: 'loading' }
  | { readonly state: 'ready' }
  | { readonly state: 'denied' }
  | { readonly state: 'limited' }
  | { readonly state: 'error'; readonly requestId: string | null }

/** True when the fresh list shows an upload that is new, or one whose state moved. */
function statesChanged(shown: readonly UploadItem[], fresh: readonly UploadItem[]): boolean {
  const before = new Map(shown.map((item) => [item.id, item.state]))
  return fresh.some((item) => before.get(item.id) !== item.state)
}

function merged(shown: readonly UploadItem[], fresh: readonly UploadItem[]): UploadItem[] {
  const byId = new Map(fresh.map((item) => [item.id, item]))
  const known = new Set(shown.map((item) => item.id))
  return [...fresh.filter((item) => !known.has(item.id)), ...shown.map((item) => byId.get(item.id) ?? item)]
}

/** Uploads asked for in the first request of a poll: every upload shown, up to the server's 100. */
function pollLimit(shown: readonly UploadItem[]): number {
  return Math.max(PAGE_SIZE, Math.min(100, shown.length))
}

/**
 * One poll: one list request for every upload shown, never one per file. Only when more than
 * 100 are shown and one of those further down can still move does it follow the cursor, a page
 * of 100 at a time, until that upload is answered: an upload shown as waiting is never left
 * without an answer. A page that fails ends the round with what was read.
 */
export async function pollShown(shown: readonly UploadItem[], signal: AbortSignal): Promise<ApiResult<UploadsPage>> {
  const first = await fetchUploads(null, pollLimit(shown), signal)
  if (first.kind !== 'ok') {
    return first
  }
  const items = [...first.data.items]
  let cursor = first.data.nextCursor
  let retryAfter = first.data.retryAfter
  const unanswered = () => {
    const answered = new Set(items.map((item) => item.id))
    return shown.some((item) => isMoving(item) && !answered.has(item.id))
  }
  // No more pages than the uploads shown can fill.
  for (let pages = Math.ceil(shown.length / 100); pages > 0 && cursor !== null && unanswered(); pages -= 1) {
    const next = await fetchUploads(cursor, 100, signal)
    if (next.kind !== 'ok') {
      break
    }
    items.push(...next.data.items)
    cursor = next.data.nextCursor
    retryAfter = Math.max(retryAfter ?? 0, next.data.retryAfter ?? 0) || null
  }
  return { kind: 'ok', data: { items, nextCursor: cursor, retryAfter } }
}

/**
 * Uploading contracts and the caller's own uploads (P-23, `contract:upload`). The list is polled
 * only while an upload shown is queued or being processed: one list request for all of them,
 * 2 s, 4 s, 8 s … 30 s, from 2 s again when a state changes, never while the tab is hidden, and
 * never sooner than the server's `Retry-After`.
 */
export function UploadsScreen({ me, onSessionEnded }: { readonly me: Me; readonly onSessionEnded: () => void }) {
  const anyCity = uploadsIntoAnyCity(me)
  // Without contract:assign_city the cities are exactly those of /me; GET /api/cities is not called.
  const [catalogue, setCatalogue] = useState<readonly City[] | null>(null)
  const [catalogueFailed, setCatalogueFailed] = useState(false)
  const cities = anyCity ? catalogue : me.cities

  const [items, setItems] = useState<readonly UploadItem[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreProblem, setMoreProblem] = useState<string | null>(null)
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden')
  // Raised when a poll failed, so the next one is scheduled although the list did not change.
  const [pollRound, setPollRound] = useState(0)
  const delay = useRef(POLL_FIRST_MS)
  const serverPause = useRef<number | null>(null)

  useEffect(() => {
    if (!anyCity) {
      return
    }
    const controller = new AbortController()
    void fetchActiveCities(controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        setCatalogue(result.data)
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else {
        // A version or a renewal needs no city list: the form stays usable for those.
        setCatalogue([])
        setCatalogueFailed(true)
      }
    })
    return () => {
      controller.abort()
    }
  }, [anyCity, onSessionEnded])

  useEffect(() => {
    const controller = new AbortController()
    void fetchUploads(null, PAGE_SIZE, controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      switch (result.kind) {
        case 'ok':
          serverPause.current = result.data.retryAfter
          // An upload accepted while this answer was on its way is not in it: it stays first.
          setItems((shown) => {
            const listed = new Set(result.data.items.map((item) => item.id))
            return [...shown.filter((item) => !listed.has(item.id)), ...result.data.items]
          })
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
    }
  }, [onSessionEnded])

  useEffect(() => {
    const onChange = () => {
      setVisible(document.visibilityState !== 'hidden')
    }
    document.addEventListener('visibilitychange', onChange)
    return () => {
      document.removeEventListener('visibilitychange', onChange)
    }
  }, [])

  const ready = load.state === 'ready'
  const moving = ready && items.some(isMoving)

  useEffect(() => {
    // Not while a further page loads: a poll on its way then would replace the list that page
    // is added to. It starts again, from the longer list, when the page has arrived.
    if (!moving || !visible || loadingMore) {
      return
    }
    const controller = new AbortController()
    const pause = Math.max(delay.current, (serverPause.current ?? 0) * 1000)
    const timer = setTimeout(() => {
      void pollShown(items, controller.signal).then((result) => {
        if (controller.signal.aborted) {
          return
        }
        if (result.kind === 'ok') {
          delay.current = statesChanged(items, result.data.items)
            ? POLL_FIRST_MS
            : Math.min(POLL_MAX_MS, delay.current * 2)
          serverPause.current = result.data.retryAfter
          if (items.length <= pollLimit(items)) {
            setItems(result.data.items)
            setCursor(result.data.nextCursor)
          } else {
            setItems(merged(items, result.data.items))
          }
        } else if (result.kind === 'unauthorized') {
          onSessionEnded()
        } else if (result.kind === 'forbidden' || result.kind === 'notFound') {
          // The grant was taken away: the uploads are no longer the caller's to see.
          setItems([])
          setCursor(null)
          setLoad({ state: 'denied' })
        } else {
          // A refused or failed poll shows nothing; the next one waits longer, and no sooner
          // than the Retry-After of a 429.
          delay.current = Math.min(POLL_MAX_MS, delay.current * 2)
          if (result.kind === 'limited' && result.retryAfter !== undefined) {
            serverPause.current = result.retryAfter
          }
          setPollRound((count) => count + 1)
        }
      })
    }, pause)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [moving, visible, loadingMore, items, pollRound, onSessionEnded])

  function uploaded(item: UploadItem) {
    delay.current = POLL_FIRST_MS
    setItems((shown) => [item, ...shown.filter((other) => other.id !== item.id)])
    if (load.state !== 'ready' && load.state !== 'denied') {
      setLoad({ state: 'ready' })
    }
  }

  async function loadMore() {
    if (cursor === null || loadingMore) {
      return
    }
    setLoadingMore(true)
    setMoreProblem(null)
    const result = await fetchUploads(cursor, PAGE_SIZE)
    setLoadingMore(false)
    if (result.kind === 'ok') {
      // Before the items: the poll they start again waits for this answer's pause too.
      serverPause.current = result.data.retryAfter
      setItems((shown) => {
        const known = new Set(shown.map((item) => item.id))
        return [...shown, ...result.data.items.filter((item) => !known.has(item.id))]
      })
      setCursor(result.data.nextCursor)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else if (result.kind === 'forbidden' || result.kind === 'notFound') {
      // The grant was taken away: as on the first load and on a poll, no form and no list.
      setItems([])
      setCursor(null)
      setLoad({ state: 'denied' })
    } else {
      setMoreProblem(
        result.kind === 'limited' ? 'حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.' : 'تعذّر تحميل المزيد.',
      )
    }
  }

  return (
    <section className="panel" aria-labelledby="uploads-title" aria-busy={load.state === 'loading'}>
      <h2 id="uploads-title" className="panel__title">
        رفع العقود
      </h2>
      <p className="muted">
        يُفحص كل ملف ثم يُعالج، ولا يظهر العقد لقرّاء المدينة إلا بعد أن يؤكده مسؤول النظام.
      </p>

      {load.state === 'denied' ? (
        <p className="problem" role="alert">
          لا تملك صلاحية رفع العقود.
        </p>
      ) : cities === null ? (
        <p className="muted" role="status">
          جارٍ تحميل المدن…
        </p>
      ) : (
        <>
          {catalogueFailed && (
            <p className="problem" role="alert">
              تعذّر تحميل قائمة المدن، فلا يمكن رفع عقد جديد الآن. يمكنك رفع نسخة أو تجديد لعقد موجود.
            </p>
          )}
          {!catalogueFailed && cities.length === 0 && (
            <p className="notice" role="note">
              لا توجد مدينة مسندة إليك، فلا يمكنك رفع عقد جديد.
            </p>
          )}
          <UploadForm cities={cities} onUploaded={uploaded} onSessionEnded={onSessionEnded} />
        </>
      )}

      <h3 id="my-uploads-title" className="admin__subtitle">
        ملفاتي المرفوعة
      </h3>
      {load.state === 'loading' && (
        <p className="muted" role="status">
          جارٍ التحميل…
        </p>
      )}
      {load.state === 'limited' && (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا ثم أعد تحميل الصفحة.
        </p>
      )}
      {load.state === 'error' && (
        <div className="problem" role="alert">
          <p>تعذّر تحميل ملفاتك المرفوعة.</p>
          {load.requestId !== null && (
            <p>
              رقم الطلب: <code dir="ltr">{load.requestId}</code>
            </p>
          )}
        </div>
      )}
      {ready && items.length === 0 && <p className="muted">لم ترفع أي ملف بعد.</p>}
      {ready && items.length > 0 && (
        <div className="table-scroll">
          <table className="table" aria-labelledby="my-uploads-title">
            <thead>
              <tr>
                <th scope="col">تاريخ الرفع</th>
                <th scope="col">النوع</th>
                <th scope="col">المدينة</th>
                <th scope="col">العقد المستهدف</th>
                <th scope="col">اسم المعرض المقترح</th>
                <th scope="col">الحالة</th>
                <th scope="col">العقد</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>{formatDate(item.createdAt.slice(0, 10))}</td>
                  <td>{KIND_LABELS[item.kind]}</td>
                  <td>{item.city.nameAr}</td>
                  <td className="table__code">
                    {item.targetContractNumber === null ? '—' : <bdi dir="ltr">{item.targetContractNumber}</bdi>}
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
                    {item.contractId === null ? (
                      '—'
                    ) : (
                      <Link to={`/contracts/${item.contractId}`}>فتح العقد</Link>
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
    </section>
  )
}
