// Where the demo build is served for this run: playwright.config.ts picks the port (a free pair, or
// MUXTOWER_E2E_PORT) and passes it on through the environment. No fixed fallback: a spec run without the
// config would test whatever else answers on that port.
const demo = process.env.MUXTOWER_E2E_DEMO
if (!demo) throw new Error('MUXTOWER_E2E_DEMO is unset: run the e2e suite through playwright.config.ts')

/** The demo app's base URL, ending in "/". */
export const DEMO: string = demo
