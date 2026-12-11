import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useDaemonsStore } from '@/lib/daemons/store'
import { DAEMON_URL } from './server'

export function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

export function addDaemon(token: string | null = 'good') {
  useDaemonsStore.setState({ daemons: [] })
  return useDaemonsStore.getState().add({ name: 'box', url: DAEMON_URL, token })
}

/** For a test that renders a route's own component: the router plugin splits it into a chunk of its own
 *  (`autoCodeSplitting`), loaded on its first render, so a test would wait in a findBy for its modules to be
 *  transformed (seconds under load). Loaded once before, in `beforeAll` (with a timeout of its own, as
 *  loading), the tests time the page alone: `beforeAll(() => preloadRoute(Route), 60_000)`. */
export async function preloadRoute(route: { options: { component?: unknown } }): Promise<void> {
  await (route.options.component as { preload?: () => Promise<void> } | undefined)?.preload?.()
}
