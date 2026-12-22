import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterAll, afterEach, beforeAll } from 'vitest'
import { resetBackStack } from '@/components/ui/back-stack'
import { server } from './server'

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => {
  cleanup() // no vitest globals, so Testing Library cannot register this itself
  server.resetHandlers()
  resetBackStack() // overlays closed by the cleanup: their entries' take-back is not the next test's Back
})
afterAll(() => server.close())
