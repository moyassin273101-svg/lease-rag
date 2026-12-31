// The three views of the contracts (docs/design/bulk-import-design.md, 5.1), shared by the
// readers' list and the administrators' table: the tabs, whether there is an upcoming contract,
// and the word that a search found something in another view.
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'

import type { ApiResult } from '../api/client'
import { CONTRACT_VIEWS, type ContractView } from '../api/contracts'

export const VIEW_LABELS: Readonly<Record<ContractView, string>> = {
  current: 'العقود السارية',
  upcoming: 'العقود القادمة',
  archive: 'الأرشيف',
}

/** Whether `view` holds a contract that matches; asked of the server, never guessed. */
export type ViewProbe = (view: ContractView, signal: AbortSignal) => Promise<ApiResult<boolean>>

interface ViewTabsProps {
  readonly id: string
  readonly label: string
  readonly view: ContractView
  readonly hasUpcoming: boolean
  readonly onSelect: (view: ContractView) => void
}

export const tabId = (id: string, view: ContractView) => `${id}-tab-${view}`
export const panelId = (id: string) => `${id}-panel`

/**
 * Tabs with one stop for the Tab key. The arrow keys follow the right-to-left order on the
 * screen and only move the focus; Enter or Space opens a view, so no list is asked for in passing.
 */
export function ViewTabs({ id, label, view, hasUpcoming, onSelect }: ViewTabsProps) {
  const buttons = useRef(new Map<ContractView, HTMLButtonElement>())
  const views = CONTRACT_VIEWS.filter((item) => item !== 'upcoming' || hasUpcoming || view === 'upcoming')

  function onKeyDown(event: KeyboardEvent, from: ContractView) {
    const at = views.indexOf(from)
    const to =
      event.key === 'ArrowLeft'
        ? (at + 1) % views.length
        : event.key === 'ArrowRight'
          ? (at - 1 + views.length) % views.length
          : event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? views.length - 1
              : null
    const target = to === null ? undefined : views[to]
    if (target !== undefined) {
      event.preventDefault()
      buttons.current.get(target)?.focus()
    }
  }

  return (
    <div role="tablist" aria-label={label} className="tabs__list">
      {views.map((item) => (
        <button
          key={item}
          ref={(node) => {
            if (node === null) {
              buttons.current.delete(item)
            } else {
              buttons.current.set(item, node)
            }
          }}
          type="button"
          role="tab"
          id={tabId(id, item)}
          aria-selected={item === view}
          aria-controls={panelId(id)}
          tabIndex={item === view ? 0 : -1}
          className={item === view ? 'tabs__link tabs__link--active' : 'tabs__link'}
          onClick={() => {
            onSelect(item)
          }}
          onKeyDown={(event) => {
            onKeyDown(event, item)
          }}
        >
          {VIEW_LABELS[item]}
        </button>
      ))}
    </div>
  )
}

/**
 * True once the server has returned a contract that has not started. A failed question leaves the
 * tab out and is asked again with the next listing (`listing` changes); an answer is kept.
 * `probe` and `onSessionEnded` must be stable.
 */
export function useHasUpcoming(probe: ViewProbe, listing: unknown, onSessionEnded: () => void): boolean {
  const [known, setKnown] = useState<boolean | null>(null)
  useEffect(() => {
    if (known !== null) {
      return
    }
    const controller = new AbortController()
    void probe('upcoming', controller.signal).then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        setKnown(result.data)
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      }
    })
    return () => {
      controller.abort()
    }
  }, [known, probe, listing, onSessionEnded])
  return known === true
}

/**
 * Shown when a search found nothing in the open view: names each other view that has a match, with
 * a button that opens it with the same search. Every new listing takes it away and mounts it anew.
 */
export function FoundElsewhere({
  view,
  probe,
  onOpen,
  onSessionEnded,
}: {
  readonly view: ContractView
  readonly probe: ViewProbe
  readonly onOpen: (view: ContractView) => void
  readonly onSessionEnded: () => void
}) {
  const [found, setFound] = useState<readonly ContractView[]>([])
  // The question belongs to the search that mounted this; later renders do not ask again.
  const first = useRef({ view, probe })

  useEffect(() => {
    const controller = new AbortController()
    const { view: open, probe: ask } = first.current
    const others = CONTRACT_VIEWS.filter((item) => item !== open)
    void Promise.all(others.map((item) => ask(item, controller.signal))).then((results) => {
      if (controller.signal.aborted) {
        return
      }
      if (results.some((result) => result.kind === 'unauthorized')) {
        onSessionEnded()
        return
      }
      setFound(
        others.filter((_, index) => {
          const result = results[index]
          return result?.kind === 'ok' && result.data
        }),
      )
    })
    return () => {
      controller.abort()
    }
  }, [onSessionEnded])

  return (
    <div role="status" className="found-elsewhere">
      {found.map((item) => (
        <p key={item} className="notice">
          توجد نتائج مطابقة في «{VIEW_LABELS[item]}».{' '}
          <button
            type="button"
            className="button"
            onClick={() => {
              onOpen(item)
            }}
          >
            عرضها في «{VIEW_LABELS[item]}»
          </button>
        </p>
      ))}
    </div>
  )
}
