import type { VendorMarks } from '@/lib/api/types'
import { RUNTIME_ICONS } from '@/fixtures/runtime-icons'

/**
 * The hub's vendor logos (`GET`/`PUT /v1/runtimes/marks`), only behind the `?logos` knob (e2e): `?logos=none` has
 * them on and none downloaded, `?logos=fail` too, and its download fails. Without it the demo answers as a hub
 * too old to know them (an error), so its visitors see no prompt. A download "downloads" the demo's own generic
 * shapes, drawn as masks: no vendor's logo is in the demo. Each PUT's body is kept in `window.muxtowerMarksPuts`,
 * and GETs are counted in `window.muxtowerMarksGets`, so a test sees the app ask. Kept until the page reloads.
 */
export function marksRoute(method: string, body: Record<string, unknown>): Response | null {
  const knob = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('logos')
  if (knob !== 'none' && knob !== 'fail') return null
  const seen = window as unknown as { muxtowerMarksPuts?: unknown[]; muxtowerMarksGets?: number }
  if (method === 'GET') seen.muxtowerMarksGets = (seen.muxtowerMarksGets ?? 0) + 1
  if (method === 'PUT') {
    ;(seen.muxtowerMarksPuts ??= []).push(body)
    // Only a boolean switches: a body without one (malformed, sent as {}) leaves the logos as they are.
    if (typeof body.enabled !== 'boolean') return Response.json(state)
    if (!body.enabled) state = { enabled: false, logos: {}, unavailable: [], error: null }
    else if (knob === 'fail') state = { enabled: true, logos: {}, unavailable: [], error: 'Could not reach the logo source.' }
    else
      state = {
        enabled: true,
        logos: Object.fromEntries(
          Object.entries(RUNTIME_ICONS).map(([name, icon]) => [name, { shape: icon.id, icon: icon.id, presentation: 'mask' as const }]),
        ),
        unavailable: [],
        error: null,
      }
  }
  return Response.json(state)
}

let state: VendorMarks = { enabled: true, logos: {}, unavailable: [], error: null }
