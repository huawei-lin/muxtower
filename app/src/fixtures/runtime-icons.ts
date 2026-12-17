/** Each shipped runtime's mark (its TOML's `icon`), as a daemon serves it (`GET /v1/runtimes/icons/{id}`): the
 *  generic Lucide shapes in runtimes/defaults/ (ISC, LICENSE-lucide.txt there), copied byte for byte
 *  (`runtime-icons.test.ts` checks). Made-up ids: a daemon names a mark by its content. */
export const RUNTIME_ICONS: Record<string, { id: string; file: string; svg: string }> = {
  'claude-code': {
    id: 'demo-asterisk',
    file: 'asterisk.svg',
    svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><!-- Lucide "asterisk" (ISC, see LICENSE-lucide.txt) --><path d="M12 5v14"/><path d="m18.065 8.496-12.125 7"/><path d="m5.94 8.504 12.125 7"/></svg>\n',
  },
  codex: {
    id: 'demo-hexagon',
    file: 'hexagon.svg',
    svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><!-- Lucide "hexagon" (ISC, see LICENSE-lucide.txt) --><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg>\n',
  },
  opencode: {
    id: 'demo-braces',
    file: 'braces.svg',
    svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><!-- Lucide "braces" (ISC, see LICENSE-lucide.txt) --><path d="M8 3H7a2 2 0 0 0-2 2v5a2 2 0 0 1-2 2 2 2 0 0 1 2 2v5c0 1.1.9 2 2 2h1"/><path d="M16 21h1a2 2 0 0 0 2-2v-5c0-1.1.9-2 2-2a2 2 0 0 1-2-2V5a2 2 0 0 0-2-2h-1"/></svg>\n',
  },
}

/** The mark a demo daemon serves under `id`, if any. */
export const runtimeIconSvg = (id: string) => Object.values(RUNTIME_ICONS).find((icon) => icon.id === id)?.svg
