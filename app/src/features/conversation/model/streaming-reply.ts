import type { ConversationItem } from '@/lib/api/types'

// CSI sequences (`\x1b[...m`), OSC sequences (`\x1b]...\x07` or `\x1b\\`), and 2-byte ESC sequences.
// eslint-disable-next-line no-control-regex
const ANSI_RE = /\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])/g

// Matches plain horizontal rules (`────────`) and titled composer borders (`──────── Session Title ─`).
const RULE_RE = /^─{8,}(?:[^\n]*─)?[ \t]*$/
const RULE_ONLY_RE = /^[\s─━═┄┅┈┉-]+$/
const COMPOSER_CURSOR_RE = /^[›❯>](?:[\s\u00a0]|$)/
const STICKY_PROMPT_RE = /^›[^\n]*(?:…|\.\.\.)[ \t]*$/
const BRAILLE_SPINNER_RE = /^[\u2801-\u28ff]\s+/
const CLAUDE_SPINNER_RE = /^[·✢✳✶✻✽*]\s+(?:.*(?:…\s*\(\d|\bfor\s+\d)|[^\n]*…\s*$)/
const EFFORT_STATUS_RE = /^[ \t]*[◐◑◒◓○●]\s+(?:none|minimal|low|medium|high|xhigh|max|ultra)\s+·\s+\/effort\b/i
const TIP_OR_QUEUED_START_RE = /^[ \t]*(?:⎿|└)[ \t]+(?:Tip:|Queued\b)/i
const TRAILING_CHROME_RE =
  /^(?:[•◦]\s+(?:Working\b|Queued\s+follow-up\b|Starting\s+MCP\s+servers\b|[^\n]*\([^)\n]*esc\s+to\s+i)|▸\s+(?:Worked\s+for\b|.*\(alt\+m\b)|[ \t]*Worked\s+for\s+\d+|[ \t]*\?\s+\d+\s+questions?\b|[ \t]*shift\+←|[ \t]*└[ \t]+Tip:|[ \t]+⎿\s+(?:Tip:|Queued\b)|[ \t]*(?:Ran|Running)\s+\d+\s+shell\s+commands?\b|─{8,}(?:[^\n]*─)?[ \t]*$)/i
const DIALOG_RE =
  /^[ \t]*(?:↑\/↓\s+[Nn]avigate|Accept this file edit\?|Allow calling this tool\?|Run this command\?|Would you like to (?:run|make|grant|proceed)|Question\s+\d+\/\d+:|Implement this plan\?|Do you trust|Select login method:)/

// Startup banner chrome (block-art logos, version banners, welcome mail prompts) — never an assistant reply.
const BANNER_LINE_RE = /[▀▄█▌▐▛▜▝▘▙▟]{3,}|^[ \t]*>_[ \t]+[^\n]*\(v\d+\.\d+|^[ \t]*✉[ \t]+You've got mail\b/

// Lines at column 0 that start a non-reply block (user prompts, tool runs, turn dividers, spinners, system notices).
// Deliberately excludes plain Markdown horizontal rules (`────`) so dividers inside a reply never truncate it.
const NON_REPLY_BOUNDARY_RE =
  /^(?:[›❯>](?:[\s\u00a0]|$)|■\s|▸\s|◦\s|○\s|…\s+\d+\s+more\s+actions|[\u2801-\u28ff]\s+|[·✢✳✶✻✽*]\s+|[●⏺]\s+[\w.:-]+\(|[●⏺]\s+API\s+Error:|[●⏺]\s+Monitor\s+event:|[●⏺•]\s+(?:Ran|Running|Explored|Exploring|Called|Calling|Edited|Editing|Read|Reading|Searched|Searching|Updated|Updating|Listed|Listing|Waited|Waiting|Created|Deleted|Patched|Wrote|Writing|Checked|Checking|Proposed Plan|Working|Queued|Starting\s+MCP\s+servers)\b|[●⏺•]\s+[^\n]*\([^)\n]*esc\s+to\s+i)/

// Indented boundaries between turns or collapsed tool runs (e.g. `    ▸ Ran 9 commands`, `  Worked for 6s • 11:24 AM`).
const INDENTED_TURN_BOUNDARY_RE =
  /^[ \t]+(?:Worked\s+for\s+\d+[smh]|(?:Ran|Running)\s+\d+\s+shell\s+commands?\b|▸\s+(?:Ran|Running|\d+\s+tool\s+calls?|Worked\s+for)\b|\+\s+Show\s+details\b)/

const BULLET_REPLY_RE = /^([•●⏺]) (.*)$/
// Tool output lines use `⎿` or `└ ` (corner + space), never Unicode table bottom borders (`└───`).
const TOOL_OUTPUT_LINE_RE = /^[ \t]*(?:⎿|└[ \t]+|(?:Ran|Running)\s+\d+\s+shell\s+commands?\b)/

// Box-drawing / terminal table detection.
const BOX_TABLE_LINE_RE = /^[ \t]*(?:[┌├└][─┬┼┴]+[┐┤┘]|│.*│|[^\n]*│[^\n]*|[─━]{3,}(?:[ \t]{2,}[─━]{3,})+|[─━]{2,}[┼┬┴][─━]{2,})[ \t]*$/
const TABLE_SEP_LINE_RE = /^[ \t]*(?:[─━]{3,}(?:[ \t]{2,}[─━]{3,})+|[─━]{2,}[┼┬┴][─━]{2,})[ \t]*$/
const CJK_CHAR_RE = /[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/
const BLOCK_START_RE = /^[ \t]*(?:#{1,6}\s|[-*•](?:\s|$)|\d+\.\s|>\s|```|~~~|─{4,}|━{4,}|\|)/

/** Inspection result distinguishing transient mid-redraw frames (`composer_missing`) from explicit non-reply
 *  states (`none`: tool call, dialog, thinking, or already confirmed in transcript). `rawLines` preserves
 *  the deindented terminal lines before unwrapping so alt-screen scrolling can stitch scrolled-off prefixes. */
export type StreamingInspection = { kind: 'reply'; rawLines: string[]; text: string } | { kind: 'composer_missing' } | { kind: 'none' }

/** Strips ANSI escape sequences and normalizes line endings into plain terminal lines. */
export function stripAnsi(raw: string): string {
  return raw
    .replace(ANSI_RE, '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.trimEnd())
    .join('\n')
}

/** Compact fingerprint for deduplicating terminal-rendered prose (hard-wrapped, link URLs stripped, tables
 *  drawn with box chars) against Markdown transcript items. */
function compact(text: string): string {
  return text
    .replace(/```[^\n]*/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/[`*_~#|│┌┐└┘├┤┬┴┼─━•●⏺\-+]/g, '')
    .replace(/\s+/g, '')
    .toLowerCase()
}

/** Strips the bottom composer box, footer, and active status/spinner chrome; returns null when no
 *  composer box is present near the bottom (e.g. full-screen dialogs, alternate-screen apps, or a
 *  transient mid-redraw frame). */
function bodyAboveComposer(lines: string[]): { body: string[] } | { empty: true } | null {
  let end = lines.length
  while (end > 0 && !lines[end - 1]!.trim()) end--
  if (end === 0) return null

  const searchFloor = Math.max(0, end - 30)
  let composerStart = -1
  for (let i = end - 1; i >= searchFloor; i--) {
    const line = lines[i]!
    if (!COMPOSER_CURSOR_RE.test(line)) continue
    // Ignore numbered menu choices (`› 1. Yes`, `> 1. Option`) and quoted prompts far from the bottom.
    if (/^[›❯>]\s*\d+\.\s/.test(line)) continue
    if (i > 0 && RULE_RE.test(lines[i - 1]!)) {
      composerStart = i - 1
    } else if (end - i <= 10) {
      composerStart = i
    }
    if (composerStart >= 0) break
  }
  if (composerStart <= 0) return null

  const body = lines.slice(0, composerStart)
  // Trim trailing blank lines, spinners, status lines, wrapped tips, effort badges, rules, and queued previews.
  while (body.length > 0) {
    const last = body[body.length - 1]!
    if (
      !last.trim() ||
      RULE_RE.test(last) ||
      EFFORT_STATUS_RE.test(last) ||
      BRAILLE_SPINNER_RE.test(last) ||
      CLAUDE_SPINNER_RE.test(last) ||
      TRAILING_CHROME_RE.test(last)
    ) {
      body.pop()
      continue
    }
    // Wrapped multi-line `⎿ Tip: ...` / `└ Tip: ...` / `⎿ Queued ...` on narrow phone panes.
    if (/^[ \t]{3,}\S/.test(last)) {
      let tipIdx = -1
      for (let j = body.length - 2; j >= Math.max(0, body.length - 5); j--) {
        const candidate = body[j]!
        if (TIP_OR_QUEUED_START_RE.test(candidate)) {
          tipIdx = j
          break
        }
        if (!/^[ \t]{3,}\S/.test(candidate)) break
      }
      if (tipIdx >= 0) {
        body.length = tipIdx
        continue
      }
    }
    // Claude Code queued prompt sits right above `⎿ Queued · ctrl+x ctrl+s` (already popped above) or spinner.
    if (/^❯\s/.test(last) && body.length === composerStart - 1) {
      body.pop()
      continue
    }
    break
  }
  return body.length > 0 ? { body } : { empty: true }
}

function deindentLines(lines: string[]): string[] {
  const out = lines.map((line) => (line.startsWith('  ') ? line.slice(2) : line))
  while (out.length > 0 && !out[0]!.trim()) out.shift()
  while (out.length > 0 && !out[out.length - 1]!.trim()) out.pop()
  return out
}

function isCleanRaw(lines: string[]): boolean {
  if (lines.length === 0) return false
  if (lines.some((l) => BANNER_LINE_RE.test(l))) return false
  const joined = lines.join('\n')
  return !RULE_ONLY_RE.test(joined)
}

function extractLastRawLines(body: string[]): string[] | null {
  // Never surface active confirmation/question dialogs as streaming prose.
  const tailSlice = body.slice(-12)
  if (tailSlice.some((line) => DIALOG_RE.test(line))) return null

  let topBulletIdx = -1
  let boundaryIdx = -1
  for (let i = body.length - 1; i >= 0; i--) {
    const line = body[i]!
    if (!line.trim()) continue
    if (BANNER_LINE_RE.test(line) || INDENTED_TURN_BOUNDARY_RE.test(line)) {
      boundaryIdx = i
      break
    }
    // Continuation lines are indented (or inside markdown blocks); only column-0 lines start a new block.
    if (/^[ \t]/.test(line)) continue

    if (NON_REPLY_BOUNDARY_RE.test(line)) {
      boundaryIdx = i
      break
    }

    if (BULLET_REPLY_RE.test(line)) {
      topBulletIdx = i
    }
  }

  if (topBulletIdx >= 0) {
    const first = BULLET_REPLY_RE.exec(body[topBulletIdx]!)!
    const raw = deindentLines([first[2]!, ...body.slice(topBulletIdx + 1)])
    return isCleanRaw(raw) ? raw : null
  }

  if (boundaryIdx >= 0) {
    const below = body.slice(boundaryIdx + 1)
    const firstNonBlank = below.findIndex((l) => l.trim().length > 0)
    // A sticky scrolled prompt pinned on row 0 (`› ...…`) can touch row 1 directly without a blank line.
    const stickyRowZero = boundaryIdx === 0 && STICKY_PROMPT_RE.test(body[0]!)
    if (firstNonBlank < 0 || (!stickyRowZero && firstNonBlank === 0)) return null
    const rest = below.slice(firstNonBlank)
    if (rest.some((l) => TOOL_OUTPUT_LINE_RE.test(l) || DIALOG_RE.test(l) || BANNER_LINE_RE.test(l))) return null
    const raw = deindentLines(rest)
    return isCleanRaw(raw) ? raw : null
  }

  // Long streaming reply whose opening line scrolled past the top of the scan buffer: require at least one
  // indented prose or box-table line and no tool-output or startup-banner markers.
  if (body.some((l) => TOOL_OUTPUT_LINE_RE.test(l) || BANNER_LINE_RE.test(l))) return null
  if (!body.some((l) => (l.startsWith('  ') && l.trim().length > 0) || BOX_TABLE_LINE_RE.test(l))) return null
  const raw = deindentLines(body)
  return isCleanRaw(raw) ? raw : null
}

/** Stitches scrolled-off prefix lines from `prev` onto `curr` when an alt-screen terminal scrolls the top
 *  of a long streaming reply out of its fixed viewport. Returns `curr` unchanged if there is no scroll
 *  overlap (normal scrollback growth or a brand-new reply). */
export function stitchRawLines(prev: readonly string[], curr: readonly string[]): string[] {
  if (prev.length === 0 || curr.length === 0) return [...curr]
  const firstCurr = curr.findIndex((l) => l.trim().length > 0)
  const firstPrev = prev.findIndex((l) => l.trim().length > 0)
  if (firstCurr < 0 || firstPrev < 0) return [...curr]
  // Normal non-scrolling growth: starts at the same top line.
  if (prev[firstPrev]!.trim() === curr[firstCurr]!.trim()) return [...curr]

  // Try matching an anchor near the top of `curr` (first or second non-empty line, in case row 0 shifted
  // mid-line) against a later line in `prev` (`pIdx > firstPrev`).
  const nonEmptyCurr: number[] = []
  for (let i = firstCurr; i < curr.length && nonEmptyCurr.length < 2; i++) {
    if (curr[i]!.trim().length >= 2) nonEmptyCurr.push(i)
  }

  for (const anchorCurr of nonEmptyCurr) {
    const anchorText = curr[anchorCurr]!.trim()
    for (let p = firstPrev + 1; p < prev.length; p++) {
      if (prev[p]!.trim() !== anchorText) continue
      // Verify consecutive lines match (the last line of `prev` may be a prefix of `curr`'s growing line).
      let matchedLines = 1
      let matchedChars = anchorText.length
      let pi = p + 1
      let ci = anchorCurr + 1
      while (pi < prev.length && ci < curr.length && matchedLines < 4) {
        const pt = prev[pi]!.trim()
        const ct = curr[ci]!.trim()
        if (!pt && !ct) {
          pi++
          ci++
          continue
        }
        const ok = pt === ct || (pi === prev.length - 1 && pt.length >= 2 && ct.startsWith(pt))
        if (!ok) break
        matchedLines++
        matchedChars += pt.length
        pi++
        ci++
      }
      if (matchedLines >= 2 || matchedChars >= 16) {
        return [...prev.slice(0, p), ...curr.slice(anchorCurr)]
      }
    }
  }
  return [...curr]
}

function shouldJoinWithoutSpace(a: string, b: string): boolean {
  const lastChar = a[a.length - 1] ?? ''
  const firstChar = b[0] ?? ''
  return CJK_CHAR_RE.test(lastChar) || CJK_CHAR_RE.test(firstChar)
}

/** Converts deindented terminal lines into clean Markdown for `ConversationView`:
 *  - fences Unicode box-drawing / column tables so Markdown never collapses them into a run-on line,
 *  - normalizes `•` terminal bullets (including wrapped bare `•\n...`) into Markdown `- ` list items,
 *  - unwraps hard-wrapped prose lines cleanly without inserting spaces inside CJK words. */
export function formatTerminalProse(rawLines: readonly string[]): string {
  // First mark which lines belong to a rendered terminal box-drawing table.
  const isTable = rawLines.map((l) => BOX_TABLE_LINE_RE.test(l))
  for (let i = 0; i < rawLines.length; i++) {
    if (!TABLE_SEP_LINE_RE.test(rawLines[i]!)) continue
    // Borderless table header/data rows immediately above or below `━━━  ━━━` / `───  ───` / `───┼───`.
    if (i > 0 && rawLines[i - 1]!.trim() && !BLOCK_START_RE.test(rawLines[i - 1]!)) {
      isTable[i - 1] = true
    }
    if (i + 1 < rawLines.length && rawLines[i + 1]!.trim() && !BLOCK_START_RE.test(rawLines[i + 1]!)) {
      isTable[i + 1] = true
    }
  }

  const out: string[] = []
  let inFence = false
  let i = 0
  while (i < rawLines.length) {
    const line = rawLines[i]!
    if (/^[ \t]*(?:```|~~~)/.test(line)) {
      inFence = !inFence
      out.push(line)
      i++
      continue
    }
    if (inFence) {
      out.push(line)
      i++
      continue
    }

    // Fence contiguous box-drawing tables so column alignment stays readable while streaming.
    if (isTable[i]) {
      const start = i
      while (i < rawLines.length && isTable[i]) i++
      if (out.length > 0 && out[out.length - 1] !== '') out.push('')
      out.push('```text', ...rawLines.slice(start, i), '```')
      continue
    }

    const trimmed = line.trim()
    if (!trimmed) {
      if (out.length > 0 && out[out.length - 1] !== '') out.push('')
      i++
      continue
    }

    // Drop a lone trailing incomplete bullet glyph (`-` / `•`) before its first character arrives.
    if ((trimmed === '-' || trimmed === '•') && i === rawLines.length - 1) {
      i++
      continue
    }

    // Bare `•` wrapped onto its own line before its text (`•\n采用渐进式...`).
    if (trimmed === '•' && i + 1 < rawLines.length && rawLines[i + 1]!.trim() && !isTable[i + 1]) {
      out.push(`- ${rawLines[i + 1]!.trim()}`)
      i += 2
      continue
    }

    // Terminal bullet `• item` -> Markdown `- item`.
    const bulletMatch = /^[ \t]*•[ \t]+(.*)$/.exec(line)
    if (bulletMatch) {
      out.push(`- ${bulletMatch[1]!.trimEnd()}`)
      i++
      continue
    }

    // Unwrap continuation lines of a paragraph or list item while preserving structural boundaries.
    const prev = out[out.length - 1]
    const prevIsJoinable =
      prev !== undefined && prev !== '' && prev !== '```' && !/^#{1,6}\s/.test(prev) && !/^─{4,}/.test(prev) && !RULE_ONLY_RE.test(prev)
    if (prevIsJoinable && !BLOCK_START_RE.test(line)) {
      const sep = shouldJoinWithoutSpace(prev, trimmed) ? '' : ' '
      out[out.length - 1] = prev + sep + trimmed
      i++
      continue
    }

    out.push(trimmed)
    i++
  }

  while (out.length > 0 && out[out.length - 1] === '') out.pop()
  return out.join('\n')
}

function overlapsCompact(cand: string, item: string): boolean {
  if (!cand || !item) return false
  if (item.includes(cand) || item.endsWith(cand)) return true
  if (item.length >= 20 && cand.includes(item)) return true
  if (cand.length < 40 || item.length < 40) return false
  // Sample 5 evenly-spaced 16-char windows so minor terminal formatting differences (tables, formulas, links)
  // still deduplicate reliably against the confirmed Markdown transcript item.
  const win = 16
  const maxStart = cand.length - win
  let hits = 0
  const samples = 5
  for (let s = 0; s < samples; s++) {
    const pos = Math.round((maxStart * s) / (samples - 1))
    if (item.includes(cand.slice(pos, pos + win))) hits++
  }
  return hits >= 3
}

export function isReplyAlreadyInItems(candidate: string, items: readonly ConversationItem[], outgoing: readonly string[] = []): boolean {
  const candCompact = compact(candidate)
  if (candCompact.length < 2) return true
  for (const text of outgoing) {
    const outCompact = compact(text)
    if (overlapsCompact(candCompact, outCompact)) return true
  }
  let replies = 0
  let prompts = 0
  for (let i = items.length - 1; i >= 0 && (replies < 6 || prompts < 2); i--) {
    const item = items[i]!
    if (item.kind !== 'reply' && item.kind !== 'prompt') continue
    if (item.kind === 'reply') {
      if (replies >= 6) continue
      replies++
    } else {
      if (prompts >= 2) continue
      prompts++
    }
    const text = item.text
    if (!text) continue
    if (overlapsCompact(candCompact, compact(text))) return true
  }
  return false
}

/**
 * Inspects the terminal screen for an in-progress assistant reply when the agent's transcript file has
 * not yet flushed it, separating transient mid-redraw frames (`composer_missing`) from real non-reply
 * states (`none`).
 */
export function inspectStreamingReply(
  ansi: string | undefined,
  items: readonly ConversationItem[],
  outgoing: readonly string[] = [],
): StreamingInspection {
  if (!ansi) return { kind: 'none' }
  const plain = stripAnsi(ansi)
  // Scan a generous tail window so long multi-paragraph streaming replies retain their opening boundary.
  const allLines = plain.split('\n')
  const tail = allLines.length > 600 ? allLines.slice(-600) : allLines
  const above = bodyAboveComposer(tail)
  if (above === null) {
    // Full-screen dialogs are explicit non-replies; a missing composer without a dialog is likely a redraw frame.
    const recent = tail.slice(-16)
    return recent.some((line) => DIALOG_RE.test(line)) ? { kind: 'none' } : { kind: 'composer_missing' }
  }
  if ('empty' in above) return { kind: 'none' }
  const rawLines = extractLastRawLines(above.body)
  if (!rawLines) return { kind: 'none' }
  const formatted = formatTerminalProse(rawLines)
  if (!formatted || isReplyAlreadyInItems(formatted, items, outgoing)) return { kind: 'none' }
  return { kind: 'reply', rawLines, text: formatted }
}

/**
 * Extracts an in-progress assistant reply currently streaming on the terminal screen when the agent's
 * transcript file has not yet flushed that reply. Returns null when the agent is thinking, running a
 * tool, showing a dialog, or when the visible reply is already present in `items`.
 */
export function extractStreamingReply(
  ansi: string | undefined,
  items: readonly ConversationItem[],
  outgoing: readonly string[] = [],
): string | null {
  const result = inspectStreamingReply(ansi, items, outgoing)
  return result.kind === 'reply' ? result.text : null
}
