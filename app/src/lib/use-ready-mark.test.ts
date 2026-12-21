import { renderHook } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import { READY_ATTRIBUTE, useReadyMark } from './use-ready-mark'

afterEach(() => document.documentElement.removeAttribute(READY_ATTRIBUTE))

test('marks the page once ready, and keeps the mark', () => {
  const { rerender } = renderHook(({ ready }) => useReadyMark(ready), { initialProps: { ready: false } })
  expect(document.documentElement.hasAttribute(READY_ATTRIBUTE)).toBe(false)
  rerender({ ready: true })
  expect(document.documentElement.hasAttribute(READY_ATTRIBUTE)).toBe(true)
  rerender({ ready: false }) // a daemon added later, its sessions on their way: the first paint was still done
  expect(document.documentElement.hasAttribute(READY_ATTRIBUTE)).toBe(true)
})
