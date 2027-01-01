import type { ConversationItem } from '@/lib/api/types'

// CSI sequences (`\x1b[...m`), OSC sequences (`\x1b]...\x07` or `\x1b\\`), and 2-byte ESC sequences.
// eslint-disable-next-line no-control-regex
const ANSI_RE = /\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])/g

// Matches plain horizontal rules (`────────`) and titled composer borders (`──────── Session Title ─`).
const RULE_RE = /^─{8,}(?:[^\n]*─)?[ \t]*$/
const RULE_ONLY_RE = /^[\s─━═┄┅┈┉-]+$/
const COMPOSER_CURSOR_RE = /^[›❯>](?:[\s\u00a0]|$)/
const BRAILLE_SPINNER_RE = /^[\u2801-\u28ff]\s+/
const CLAUDE_SPINNER_RE = /^[·✢✳✶✻✽*]\s+(?:.*(?:…\s*\(\d|\bfor\s+\d)|[^\n]*…\s*$)/
const TRAILING_CHROME_RE =
  /^(?:[•◦]\s+(?:Working\b|Queued\s+follow-up\b)|▸\s+(?:Worked\s+for\b|.*\(alt\+m\b)|[ \t]*Worked\s+for\s+\d+|[ \t]*\?\s+\d+\s+questions?\b|[ \t]*shift\+←|[ \t]*└[ \t]+Tip:|[ \t]+⎿\s+Queued\b|[ \t]*(?:Ran|Running)\s+\d+\s+shell\s+commands?\b|─{8,}(?:[^\n]*─)?[ \t]*$)/i
const DIALOG_RE =
  /^[ \t]*(?:↑\/↓\s+[Nn]avigate|Accept this file edit\?|Allow calling this tool\?|Run this command\?|Would you like to (?:run|make|grant|proceed)|Question\s+\d+\/\d+:|Implement this plan\?|Do you trust|Select login method:)/

// Lines that start a non-reply block (user prompts, tool runs, turn dividers, spinners, system notices).
// Deliberately excludes plain Markdown horizontal rules (`────`) so dividers inside a reply never truncate it.
const NON_REPLY_BOUNDARY_RE =
  /^(?:[›❯>](?:[\s\u00a0]|$)|■\s|▸\s|◦\s|○\s|…\s+\d+\s+more\s+actions|[\u2801-\u28ff]\s+|[·✢✳✶✻✽*]\s+|[●⏺]\s+[\w.:-]+\(|[●⏺]\s+API\s+Error:|[●⏺]\s+Monitor\s+event:|[●⏺•]\s+(?:Ran|Running|Explored|Exploring|Called|Calling|Edited|Editing|Read|Reading|Searched|Searching|Updated|Updating|Listed|Listing|Waited|Waiting|Created|Deleted|Patched|Wrote|Writing|Checked|Checking|Proposed Plan|Working|Queued)\b)/

// Indented turn separators printed between finished turns (e.g. Codex `  Worked for 6s • 11:24 AM`).
const INDENTED_TURN_BOUNDARY_RE = /^[ \t]+(?:Worked\s+for\s+\d+[smh]|(?:Ran|Running)\s+\d+\s+shell\s+commands?\b)/

const BULLET_REPLY_RE = /^([•●⏺]) (.*)$/
// Tool output lines use `⎿` or `└ ` (corner + space), never Unicode table bottom borders (`└───`).
const TOOL_OUTPUT_LINE_RE = /^[ \t]*(?:⎿|└[ \t]+|(?:Ran|Running)\s+\d+\s+shell\s+commands?\b)/

/** Inspection result distinguishing transient mid-redraw frames (`composer_missing`) from explicit non-reply
 *  states (`none`: tool call, dialog, thinking, or already confirmed in transcript). */
export type StreamingInspection = { kind: 'reply'; text: string } | { kind: 'composer_missing' } | { kind: 'none' }

/** Strips ANSI escape sequences and normalizes line endings into plain terminal lines. */
export function stripAnsi(raw: string): string {
  return raw
    .replace(ANSI_RE, '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.trimEnd())
    .join('\n')
}

/** Normalizes text for deduplicating terminal-rendered plain text against Markdown transcript items. */
function comparable(text: string): string {
  return text
    .replace(/```[^\n]*/g, ' ')
    .replace(/[`*_~]/g, '')
    .replace(/(^|\n)[ \t]*(?:#{1,6}\s+|>\s+|[-*•●⏺]\s+)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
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
  // Trim trailing blank lines, spinners, status lines, tips, rules, and queued message previews above the composer.
  while (body.length > 0) {
    const last = body[body.length - 1]!
    if (
      !last.trim() ||
      RULE_RE.test(last) ||
      BRAILLE_SPINNER_RE.test(last) ||
      CLAUDE_SPINNER_RE.test(last) ||
      TRAILING_CHROME_RE.test(last)
    ) {
      body.pop()
      continue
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

function deindent(lines: string[]): string {
  const out = lines.map((line) => (line.startsWith('  ') ? line.slice(2) : line))
  while (out.length > 0 && !out[0]!.trim()) out.shift()
  while (out.length > 0 && !out[out.length - 1]!.trim()) out.pop()
  return out.join('\n')
}

function cleanCandidate(text: string): string | null {
  if (!text || RULE_ONLY_RE.test(text)) return null
  return text
}

function extractLastBlock(body: string[]): string | null {
  // Never surface active confirmation/question dialogs as streaming prose.
  const tailSlice = body.slice(-12)
  if (tailSlice.some((line) => DIALOG_RE.test(line))) return null

  let topBulletIdx = -1
  let boundaryIdx = -1
  for (let i = body.length - 1; i >= 0; i--) {
    const line = body[i]!
    if (!line.trim()) continue
    if (INDENTED_TURN_BOUNDARY_RE.test(line)) {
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
    const rest = [first[2]!, ...body.slice(topBulletIdx + 1)]
    return cleanCandidate(deindent(rest))
  }

  if (boundaryIdx >= 0) {
    // Un-bulleted reply below a boundary (e.g. Antigravity prose below `○ Thought for …` or `● Ran …`):
    // require a blank line separating it from the boundary and no tool-output markers.
    const below = body.slice(boundaryIdx + 1)
    const firstNonBlank = below.findIndex((l) => l.trim().length > 0)
    if (firstNonBlank <= 0) return null
    const rest = below.slice(firstNonBlank)
    if (rest.some((l) => TOOL_OUTPUT_LINE_RE.test(l) || DIALOG_RE.test(l))) return null
    return cleanCandidate(deindent(rest))
  }

  // Long streaming reply whose opening line scrolled past the top of the scan buffer: require at least one
  // indented prose line and no tool-output markers.
  if (body.some((l) => TOOL_OUTPUT_LINE_RE.test(l))) return null
  if (!body.some((l) => l.startsWith('  ') && l.trim().length > 0)) return null
  return cleanCandidate(deindent(body))
}

export function isReplyAlreadyInItems(candidate: string, items: readonly ConversationItem[], outgoing: readonly string[] = []): boolean {
  const candNorm = comparable(candidate)
  if (candNorm.length < 2) return true
  for (const text of outgoing) {
    const outNorm = comparable(text)
    if (!outNorm) continue
    if (outNorm.includes(candNorm) || (outNorm.length >= 20 && candNorm.includes(outNorm))) return true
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
    const itemNorm = comparable(text)
    if (!itemNorm) continue
    if (itemNorm.includes(candNorm) || itemNorm.endsWith(candNorm)) return true
    if (itemNorm.length >= 20 && candNorm.includes(itemNorm)) return true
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
  const candidate = extractLastBlock(above.body)
  if (!candidate) return { kind: 'none' }
  if (isReplyAlreadyInItems(candidate, items, outgoing)) return { kind: 'none' }
  return { kind: 'reply', text: candidate }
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
