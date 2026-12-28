import { useCallback, useEffect, useState } from 'react'
import { get } from './api'
import { useStore } from './store'
import type { LiveState } from './types'

/** What Castwerk knows about the stream of a project, kept up to date. Without a number, of the first project of this person. */
export function useLive(brand = 0): [LiveState | undefined, (live: LiveState) => void, () => void] {
  const { onEvent } = useStore()
  // By project, so that a late answer never shows the stream of the one that was chosen before.
  const [known, setKnown] = useState<Record<number, LiveState>>({})
  const setLive = useCallback((live: LiveState) => setKnown((old) => ({ ...old, [brand]: live })), [brand])
  const load = useCallback(() => void get<LiveState>(`/live${brand ? `?brand=${brand}` : ''}`).then(setLive, () => {}), [brand, setLive])
  useEffect(load, [load])
  useEffect(() => onEvent((event) => { if (event.kind === 'live' || event.kind === 'posts') load() }), [onEvent, load])
  return [known[brand], setLive, load]
}

/** The text as the public would read it, with an example for what only the stream will tell. */
export const example = (text: string, live?: LiveState) => text.replace(/\{(title|game|channel|link)\}/g, (hole, name: string) => live?.sample[name] ?? hole)
