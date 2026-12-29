import { useSyncExternalStore } from 'react'

const KEY = 'reviewer'
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function setName(name: string) {
  localStorage.setItem(KEY, name)
  listeners.forEach((notify) => notify())
}

/** The reviewer's name, shared by every form and remembered in this browser. Not a login. */
export function useReviewer(): [string, (name: string) => void] {
  return [useSyncExternalStore(subscribe, () => localStorage.getItem(KEY) ?? ''), setName]
}
