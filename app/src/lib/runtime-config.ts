import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { normalizeUrl, useDaemonsStore, useUnpairedDaemons } from '@/lib/daemons/store'

/**
 * Optional `/config.json` served next to index.html. Nothing about a daemon is baked into the bundle.
 *
 * - The daemon's bundled UI gets `{ "daemons": [{ "name", "url" }] }` (itself, unpaired).
 * - A self-hosted deployment may preset daemons. A preset `token` is used only when the deployment also
 *   sets `acknowledge_public_tokens: true`, because anyone who can load the page can read it.
 */
export interface RuntimeConfig {
  daemons?: Array<{ name: string; url: string; token?: string }>
  acknowledge_public_tokens?: boolean
  bundled_origin?: boolean
}

export async function loadRuntimeConfig(): Promise<RuntimeConfig> {
  try {
    const res = await fetch(`${import.meta.env.BASE_URL}config.json`, { cache: 'no-store' })
    if (!res.ok) return {}
    const config = (await res.json()) as RuntimeConfig
    return resolveBundledOrigin(config, location.origin)
  } catch {
    return {}
  }
}

export function useRuntimeConfig() {
  return useQuery({ queryKey: ['runtime-config'], queryFn: loadRuntimeConfig, staleTime: Infinity })
}

/** Adds the configured daemons to this device's list (mounted once, in the root layout). */
export function useConfiguredDaemons() {
  const { data } = useRuntimeConfig()
  useEffect(() => {
    if (!data?.daemons) return
    const { daemons, add } = useDaemonsStore.getState()
    for (const entry of data.daemons) {
      const url = normalizeUrl(entry.url)
      const known = daemons.find((d) => d.url === url)
      const token = data.acknowledge_public_tokens && entry.token ? entry.token : null
      if (!known) add({ name: entry.name, url, token, preset: token !== null })
      else if (token && !known.token) add({ ...known, token, preset: true })
    }
  }, [data])
}

/** True when the deployment ships tokens it did not acknowledge (they are ignored, but should be removed). */
export const hasUnacknowledgedTokens = (config: RuntimeConfig | undefined) =>
  !!config?.daemons?.some((d) => d.token) && !config.acknowledge_public_tokens

// Only an inferred bundled address follows the browser through a reverse proxy.
// Never move credentials, even when the deployment did not acknowledge them.
export function resolveBundledOrigin(config: RuntimeConfig, origin: string): RuntimeConfig {
  const entries = config.daemons
  if (config.bundled_origin !== true || entries?.length !== 1 || 'token' in entries[0] || !/^https?:\/\//.test(origin)) return config
  // Keep an ASGI root_path. Only replace the inferred protocol and authority.
  let inferred: URL
  try {
    inferred = new URL(entries[0].url)
  } catch {
    return config
  }
  if (!['http:', 'https:'].includes(inferred.protocol) || inferred.username || inferred.password || inferred.search || inferred.hash)
    return config
  const url = normalizeUrl(origin + inferred.pathname)
  return { ...config, daemons: [{ ...entries[0], url }] }
}

/** Config arrives after persisted daemons. Wait for it before offering a destination for a code. */
export function usePairDestination() {
  const saved = useUnpairedDaemons()
  const { data, isPending } = useRuntimeConfig()
  const current = data?.daemons?.flatMap(({ url }) => saved.filter((d) => d.url === normalizeUrl(url)))
  const preferred = current?.find((d) => d.url === location.origin) ?? current?.find((d) => /^https:\/\//i.test(d.url))
  return { isPending, target: preferred ?? current?.[0] ?? (data?.daemons?.length ? undefined : saved[0]) }
}
