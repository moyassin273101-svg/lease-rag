import { useEffect, useState } from 'react'

export type PortState<T> =
  | { readonly state: 'loading' }
  | { readonly state: 'unavailable' }
  | { readonly state: 'ready'; readonly port: T }

/**
 * Loads a port once. `unavailable` means there is no implementation in this build: the screen
 * then says "not available yet" instead of showing mock data.
 */
export function usePort<T>(load: () => Promise<T | null>): PortState<T> {
  const [value, setValue] = useState<PortState<T>>({ state: 'loading' })
  useEffect(() => {
    let active = true
    void load()
      .catch(() => null)
      .then((port) => {
        if (active) {
          setValue(port === null ? { state: 'unavailable' } : { state: 'ready', port })
        }
      })
    return () => {
      active = false
    }
  }, [load])
  return value
}

export type DataState<T> =
  | { readonly state: 'loading' }
  | { readonly state: 'unavailable' }
  | { readonly state: 'error' }
  | { readonly state: 'ready'; readonly data: T }

/**
 * Loads a port, then one piece of data from it. `load` and `read` must be stable (module-level
 * functions), or the data is fetched again on every render.
 */
export function usePortData<P, T>(
  load: () => Promise<P | null>,
  read: (port: P) => Promise<T>,
): DataState<T> {
  const port = usePort(load)
  const [data, setData] = useState<DataState<T>>({ state: 'loading' })
  useEffect(() => {
    if (port.state !== 'ready') {
      return
    }
    let active = true
    read(port.port).then(
      (value) => {
        if (active) {
          setData({ state: 'ready', data: value })
        }
      },
      () => {
        if (active) {
          setData({ state: 'error' })
        }
      },
    )
    return () => {
      active = false
    }
  }, [port, read])
  if (port.state !== 'ready') {
    return port
  }
  return data
}
