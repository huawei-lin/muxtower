/// <reference types="vitest/config" />
import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

const DEV_DAEMON = process.env.MUXTOWER_DEV_DAEMON ?? 'http://127.0.0.1:8741' // `muxtower serve --dev`, never the real hub's 8731
// Sub-path deployments (GitHub Pages: /<repo>/) set MUXTOWER_BASE; everything else is served at /.
const base = (process.env.MUXTOWER_BASE ?? '/').replace(/\/?$/, '/')

/** The demo build (`--mode demo`, `src/demo/`): the same app, started against a daemon simulated in the
 *  page, with no service worker and kept out of search results. */
const APP_URL = (process.env.MUXTOWER_DEMO_APP_URL ?? '').trim().replace(/"/g, '')

const demoEntry = (): Plugin => ({
  name: 'muxtower-demo-entry',
  transformIndexHtml: {
    order: 'pre',
    handler: (html) =>
      html.replace('/src/main.tsx', '/src/demo/main.ts').replace(
        '<title>muxtower</title>',
        '<title>muxtower demo</title>\n    <meta name="robots" content="noindex" />' +
          // Where the demo's "Connect your own daemon" goes (`src/demo/cta.tsx`): the build names it, the
          // repository does not; without it the demo offers no way out.
          (APP_URL ? `\n    <meta name="muxtower-app-url" content="${APP_URL}" />` : ''),
      ),
  },
})

/** The muxtower this app is part of (the daemon's package version), to tell when a daemon runs a newer one. */
const APP_VERSION = /^version\s*=\s*"([^"]+)"/m.exec(readFileSync(new URL('../daemon/pyproject.toml', import.meta.url), 'utf8'))?.[1] ?? ''

// Live mode's keyword spotter (`@sherpaw/kws`) fetches its 12 MB WebAssembly from next to itself: pointed
// at the CDN instead (the version bundled, `features/voice/live/kws.ts`), it never becomes part of the app.
const KWS_VERSION = (JSON.parse(readFileSync('node_modules/@sherpaw/kws/package.json', 'utf8')) as { version: string }).version
function kwsWasmFromCdn(): Plugin {
  const local = 'new URL("./prebuilt/kws.wasm", import.meta.url)'
  const cdn = `new URL("https://cdn.jsdelivr.net/npm/@sherpaw/kws@${KWS_VERSION}/dist/prebuilt/kws.wasm")`
  return {
    name: 'kws-wasm-from-cdn',
    enforce: 'pre',
    transform: (code, id) => (id.includes('@sherpaw/kws') && code.includes(local) ? code.replaceAll(local, cdn) : null),
  }
}

// Cloudflare Web Analytics' beacon token, for the public hosted app's build alone (`make public-app`, from
// CI's `public-app` environment): `src/lib/web-analytics.ts`. Unset (the daemon's own app, forks, local
// builds, the demo), the app has no beacon at all.
const ANALYTICS_TOKEN = (process.env.MUXTOWER_APP_ANALYTICS_TOKEN ?? '').trim()
if (ANALYTICS_TOKEN && !/^[0-9a-f]{32}$/.test(ANALYTICS_TOKEN)) throw new Error('MUXTOWER_APP_ANALYTICS_TOKEN: expected 32 hex digits')

// MUXTOWER_PROFILE=1 (measuring only): React's profiling build and unminified code, so a trace's call tree and a
// commit's fibers carry the components' names (`e2e/switch-speed.spec.ts`).
const PROFILE = process.env.MUXTOWER_PROFILE === '1'

export default defineConfig(({ mode }) => ({
  base,
  define: {
    'import.meta.env.VITE_APP_VERSION': JSON.stringify(APP_VERSION),
    'import.meta.env.VITE_WEB_ANALYTICS_TOKEN': JSON.stringify(mode === 'demo' ? '' : ANALYTICS_TOKEN),
  },
  // Source maps written beside the bundle but not linked from it ('hidden'): the stack of an error a device
  // reports (`lib/error-report.ts`) is mapped back with them, and no browser fetches them.
  build: {
    ...(mode === 'demo' ? { outDir: 'dist-demo' } : { sourcemap: 'hidden' as const }),
    ...(PROFILE ? { minify: false } : {}),
    rolldownOptions: {
      output: {
        // Put lazy Mermaid diagram/layout chunks under assets/mermaid/ so the PWA precache skips them cleanly.
        chunkFileNames: (chunk) => {
          const isMermaid =
            chunk.name.includes('mermaid') ||
            chunk.moduleIds.some((id) =>
              /node_modules\/(?:mermaid|@mermaid-js|cytoscape|elkjs|dagre-d3-es|d3-|khroma|stylis|cose-bilkent|layout-base|langium|chevrotain|lodash-es|es-toolkit)\//.test(
                id,
              ),
            )
          return isMermaid ? 'assets/mermaid/[name]-[hash].js' : 'assets/[name]-[hash].js'
        },
      },
    },
  },
  worker: { format: 'es', plugins: () => [kwsWasmFromCdn()] },
  optimizeDeps: { exclude: ['@sherpaw/kws'] },
  plugins: [
    kwsWasmFromCdn(),
    tanstackRouter({ target: 'react', autoCodeSplitting: true }),
    react(),
    tailwindcss(),
    mode === 'demo'
      ? demoEntry()
      : VitePWA({
          strategies: 'injectManifest',
          srcDir: 'src',
          filename: 'sw.ts',
          registerType: 'autoUpdate',
          injectRegister: 'auto',
          injectManifest: {
            globPatterns: ['**/*.{js,css,html,svg,png,woff2}'],
            // Mermaid diagram engines load lazily only when a reply contains a ```mermaid block: keep them
            // out of the initial PWA precache so phones do not download megabytes of layout engines upfront.
            globIgnores: ['**/mermaid/**', '**/elk-*.js', '**/cytoscape*.js', '**/*Diagram-*.js'],
          },
          devOptions: { enabled: false },
          // Fetch the manifest with cookies: behind a sign-in gate, a manifest fetched without them is the
          // sign-in page, and the browser then offers no install.
          useCredentials: true,
          manifest: {
            name: 'muxtower',
            short_name: 'muxtower',
            description: 'Approve and drive coding agents from your phone.',
            display: 'standalone',
            // The app's light background (tokens.css --color-bg); index.html sets the bars per color scheme.
            background_color: '#f8f9fa',
            theme_color: '#f8f9fa',
            start_url: base,
            scope: base,
            // PNGs from `npm run icons`: Android installs the app (and shows its notifications as the app's,
            // not the browser's) only with raster icons.
            icons: [
              { src: 'icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' },
              { src: 'icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
              { src: 'icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
              { src: 'icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
            ],
          },
        }),
  ],
  resolve: {
    dedupe: ['katex'],
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      ...(PROFILE ? { 'react-dom/client': 'react-dom/profiling' } : {}),
    },
  },
  server: {
    // Same-origin in dev, exactly like the bundled UI served by `muxtower serve`: no CORS involved.
    // The demo's hub is simulated in the page (`src/demo/`): it reaches no daemon (a dev server once fetched
    // the real hub's /config.json this way and listed it).
    proxy:
      mode === 'demo'
        ? undefined
        : {
            '/v1': { target: DEV_DAEMON, ws: true },
            '/config.json': DEV_DAEMON,
          },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'], // e2e/ is Playwright's (npm run e2e:glyphs)
    // 5 s (the default) was not enough on a loaded machine or CI runner: whole files timed out at random.
    testTimeout: 15_000,
    maxWorkers: 3, // the NAS is shared with other projects and the live hub
  },
}))
