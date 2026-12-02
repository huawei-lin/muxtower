// Enforces app/AGENTS.md › Styling: features say what a thing is, never how it looks. Outside src/components/ui
// (and the HTML that lib/ansi.ts generates): (1) no class string holds a visual class; (2) gap, padding and
// margin stay on the spacing scale; (3) no native control (<button>, <input>, <select>, <textarea>, a styled
// <a>); (4) the builders of looks (components/ui/styles) are not imported: features use the named intents
// (`ink`, `look`, components/ui/intents) and components; (5) an element takes at most one `ink` and one
// `look` (`ink.count` may join), whichever branch applies; (6) a components/ui component that has a look
// of its own takes no intent (but `Button variant="plain"`, which exists to carry one); (7) nothing acts on
// pointerdown or touchstart (app/AGENTS.md › Interaction); (8) nothing but tests imports test-only code
// (src/test, a feature's `test/` folder).
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'

const ROOT = new URL('../src', import.meta.url).pathname
const EXEMPT = new Set(['lib/ansi.ts', 'lib/api/schema.d.ts'])
const VISUAL =
  /^(?:[\w-]+:)*-?(?:text-(?!left$|right$|center$|justify$|start$|end$|wrap$|nowrap$|ellipsis$|clip$|balance$|pretty$)|font-|tracking-|leading-|uppercase$|lowercase$|capitalize$|italic$|tabular-nums$|bg-|border|divide-|rounded|shadow|ring|outline|opacity-|underline|decoration-|line-through$|no-underline$|animate-|transition|antialiased$|placeholder:|fill-|stroke-|from-|via-|to-)/
const GAP = new Set(['0', '0.5', '1', '1.5', '2', '3', '4'])
const PAD = new Set(['0', '0.5', '1', '1.5', '2', '3', '4', '6', '8', '10']) // 8, 10: an indent past an icon
const MARGIN = new Set(['0', '0.5', '1', '1.5', '2', '3', '4', 'auto'])
const CLASSY = /^[\w:/.[\]()%&!*@-]+$/ // what a class looks like
// A template literal is read with its ${…} parts taken out: what is written around them is classes too.
const LITERAL = /(\b[\w-]+=)?(?:'([^'\n]*)'|"([^"\n]*)"|`((?:[^`\\$]|\$(?!\{)|\$\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*)`)/g

const files = []
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) walk(path)
    else if (/\.tsx?$/.test(name)) files.push(path)
  }
}
walk(ROOT)

let failures = 0
const fail = (rel, text, index, what) => {
  console.error(`src/${rel}:${text.slice(0, index).split('\n').length}: ${what}`)
  failures++
}
for (const file of files) {
  const rel = relative(ROOT, file)
  if (rel.startsWith('components/ui/') || EXEMPT.has(rel) || /\.test\.tsx?$/.test(rel) || rel.endsWith('.gen.ts')) continue
  const text = readFileSync(file, 'utf8')
  // (7) Presses: nothing acts as a pointer or finger goes down (a touch that starts a scroll would set it
  // off). Features press through components/ui (Button, the press primitives in ui/press.ts); on pointerdown
  // they may only keep the focus (`keepFocus`), and they watch touchstart/pointerdown only passively (a swipe
  // being followed, never acted on there).
  for (const m of text.matchAll(/onPointerDown=\{(?!keepFocus\})|onTouchStart=/g))
    fail(rel, text, m.index, 'acts on pointerdown/touchstart: press through components/ui (ui/press.ts), see app/AGENTS.md › Interaction')
  for (const m of text.matchAll(/addEventListener\(\s*'(?:pointerdown|touchstart)'[^)]*\)/g))
    if (!/passive:\s*true/.test(m[0]))
      fail(rel, text, m.index, `a ${m[0].includes('touch') ? 'touchstart' : 'pointerdown'} listener that is not passive`)
  for (const m of text.matchAll(LITERAL)) {
    const attr = m[1]
    if (attr && attr !== 'className=') continue // another attribute's value (variant="outline"), not classes
    const tokens = (m[2] ?? m[3] ?? (m[4] ?? '').replace(/\$\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}/g, ' ')).split(/\s+/).filter(Boolean)
    if (!tokens.length || !tokens.every((t) => CLASSY.test(t))) continue
    if (tokens.length === 1 && !tokens[0].includes('-') && attr !== 'className=') continue // a bare word, not surely a class
    for (const t of tokens) {
      const bare = t.replace(/^(?:[\w-]+:)*/, '')
      if (VISUAL.test(t)) fail(rel, text, m.index, `"${t}" is a look: use a primitive, variant or role of components/ui`)
      const step = bare.match(/^-?(gap(?:-[xy])?|p[xytrbl]?|m[xytrbl]?)-(.+)$/)
      if (!step) continue
      const [, kind, value] = step
      if (value.includes('env(')) continue // the safe area: layout
      const scale = kind.startsWith('gap') ? GAP : kind.startsWith('p') ? PAD : MARGIN
      if (bare.startsWith('-') || !scale.has(value)) fail(rel, text, m.index, `"${t}" is off the spacing scale`)
    }
  }
  if (rel.endsWith('.tsx'))
    for (const m of text.matchAll(/<(button|input|select|textarea)\b|<a\b(?=[^>]*\bclassName=)/g))
      fail(rel, text, m.index, `<${m[1] ?? 'a'}>: use the components/ui control (Button, Input, Select, Textarea, FilePicker, TextLink)`)
}
// --- intents ---------------------------------------------------------------------------------------------
const intentsSource = readFileSync(join(ROOT, 'components/ui/intents.ts'), 'utf8')
const INTENT_FUNCTIONS = [...intentsSource.matchAll(/^export const (\w+) = \(/gm)].map((m) => m[1])
const LOOK = new RegExp(`\\blook\\.\\w+(?:\\.\\w+)?|\\b(?:${INTENT_FUNCTIONS.join('|')})\\(`, 'g')
const INK = /\bink\.(\w+)/g

/** Splits at top-level occurrences of `sep` (outside brackets, strings and templates). */
function splitTop(expr, sep) {
  const parts = []
  let depth = 0,
    quote = null,
    start = 0
  for (let i = 0; i < expr.length; i++) {
    const c = expr[i]
    if (quote) {
      if (c === '\\') i++
      else if (c === quote) quote = null
      continue
    }
    if (c === "'" || c === '"' || c === '`') quote = c
    else if ('([{'.includes(c)) depth++
    else if (')]}'.includes(c)) depth--
    else if (depth === 0 && expr.startsWith(sep, i)) {
      parts.push(expr.slice(start, i))
      start = i + sep.length
      i += sep.length - 1
    }
  }
  parts.push(expr.slice(start))
  return parts
}
/** How many looks and inks an element gets at once from a className expression: alternatives (`a ? b : c`,
 *  `a || b`) count their largest, `a && b` its right side, `cn(...)` and templates their parts together. */
function applied(expr) {
  expr = expr.trim()
  const q = splitTop(expr, '?')
  if (q.length > 1) {
    const [yes, no] = splitTop(q.slice(1).join('?'), ':')
    const a = applied(yes),
      b = applied(no ?? '')
    return { look: Math.max(a.look, b.look), ink: Math.max(a.ink, b.ink) }
  }
  const or = splitTop(expr, '||')
  if (or.length > 1) return or.map(applied).reduce((x, y) => ({ look: Math.max(x.look, y.look), ink: Math.max(x.ink, y.ink) }))
  const and = splitTop(expr, '&&')
  if (and.length > 1) return applied(and.at(-1))
  const call = expr.match(/^cn\(([\s\S]*)\)$/)
  if (call)
    return splitTop(call[1], ',')
      .map(applied)
      .reduce((x, y) => ({ look: x.look + y.look, ink: x.ink + y.ink }), { look: 0, ink: 0 })
  if (expr.startsWith('`') && expr.endsWith('`'))
    return [...expr.matchAll(/\$\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}/g)]
      .map((m) => applied(m[1]))
      .reduce((x, y) => ({ look: x.look + y.look, ink: x.ink + y.ink }), { look: 0, ink: 0 })
  return { look: (expr.match(LOOK) ?? []).length, ink: [...expr.matchAll(INK)].filter((m) => m[1] !== 'count').length }
}
/** Each JSX element's name, its className expression and its other attributes, roughly. */
function* elements(text) {
  for (const m of text.matchAll(/<([A-Z]\w*|[a-z][\w-]*)\b([^<>]*?)className=\{/g)) {
    let depth = 1,
      i = m.index + m[0].length
    for (; i < text.length && depth; i++) {
      if (text[i] === '{') depth++
      else if (text[i] === '}') depth--
    }
    const rest = text.slice(i, text.indexOf('>', i) + 1)
    yield { name: m[1], expr: text.slice(m.index + m[0].length, i - 1), attrs: m[2] + rest, index: m.index }
  }
}
for (const file of files) {
  const rel = relative(ROOT, file)
  if (rel.startsWith('components/ui/') || EXEMPT.has(rel) || /\.test\.tsx?$/.test(rel) || rel.endsWith('.gen.ts')) continue
  const text = readFileSync(file, 'utf8')
  for (const m of text.matchAll(/from '[^']*components\/ui\/styles'/g))
    fail(rel, text, m.index, 'imports the builders of looks: use the intents (`ink`, `look`) and components of components/ui')
  if (!rel.endsWith('.tsx')) continue
  const fromUi = new Set(
    [...text.matchAll(/import \{([^}]*)\} from '@\/components\/ui\/(?!intents|styles)[^']*'/g)].flatMap((m) =>
      m[1].split(',').map((x) => x.trim().split(' as ').pop()),
    ),
  )
  for (const el of elements(text)) {
    const { look, ink } = applied(el.expr)
    if (look > 1)
      fail(rel, text, el.index, `<${el.name}> takes ${look} looks at once: name the combination as one intent in components/ui/intents.ts`)
    if (ink > 1)
      fail(
        rel,
        text,
        el.index,
        `<${el.name}> takes ${ink} text intents at once: name the combination as one intent in components/ui/intents.ts`,
      )
    if (fromUi.has(el.name) && (look || ink) && !/variant="plain"/.test(el.attrs))
      fail(rel, text, el.index, `<${el.name}> has a look of its own: give it a variant, not an intent`)
  }
}

// --- test-only code ---------------------------------------------------------------------------------------
// (8) What only tests use stays out of the app and the demo: src/test (the test server, render helpers) and a
// feature's own test helpers (its `test/` folder) are imported only by tests (`*.test.ts(x)`) and by one
// another. Made-up data the demo shares with tests lives in src/fixtures (app/AGENTS.md › Testing).
const testOnly = (rel) => /\.test\.tsx?$/.test(rel) || /(^|\/)test\//.test(rel)
let leaks = 0
for (const file of files) {
  const rel = relative(ROOT, file)
  if (testOnly(rel)) continue
  const text = readFileSync(file, 'utf8')
  for (const m of text.matchAll(/(?:from|import)\s*\(?\s*['"]([^'"]+)['"]/g)) {
    const spec = m[1]
    const target = spec.startsWith('@/') ? spec.slice(2) : spec.startsWith('.') ? join(dirname(rel), spec) : null
    if (target === null || !testOnly(`${target}.ts`)) continue
    console.error(
      `src/${rel}:${text.slice(0, m.index).split('\n').length}: imports test-only code ("${spec}"): only tests may; shared made-up data goes in src/fixtures`,
    )
    leaks++
  }
}

if (failures) {
  console.error(`\n${failures} styling violation(s): features say what a thing is, never how it looks (app/AGENTS.md › Styling).`)
}
if (leaks) console.error(`\n${leaks} import(s) of test-only code outside tests (app/AGENTS.md › Testing).`)
if (failures || leaks) process.exit(1)
