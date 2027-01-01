import type { ConversationItem } from '@/lib/api/types'

// CSI sequences (`\x1b[...m`), OSC sequences (`\x1b]...\x07` or `\x1b\\`), and 2-byte ESC sequences.
// eslint-disable-next-line no-control-regex
const ANSI_RE = /\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])/g

const RULE_RE = /^─{8,}\s*$/
const COMPOSER_CURSOR_RE = /^[›❯>](?:[\s\u00a0]|$)/
const BRAILLE_SPINNER_RE = /^[\u2801-\u28ff]\s+/
const CLAUDE_SPINNER_RE = /^[·✢✳✶✻✽*]\s+(?:.*(?:…\s*\(\d|\bfor\s+\d)|[^\n]*…\s*$)/
const TRAILING_CHROME_RE =
  /^(?:[•◦]\s+(?:Working\b|Queued\s+follow-up\b)|▸\s+(?:Worked\s+for\b|.*\(alt\+m\b)|[ \t]*\?\s+\d+\s+questions?\b|[ \t]*shift\+←|[ \t]*└\s+Tip:|[ \t]+⎿\s+Queued\b|─{8,}\s*$)/i
const DIALOG_RE =
  /^[ \t]*(?:↑\/↓\s+[Nn]avigate|Accept this file edit\?|Allow calling this tool\?|Run this command\?|Would you like to (?:run|make|grant|proceed)|Question\s+\d+\/\d+:|Implement this plan\?|Do you trust|Select login method:)/

const NON_REPLY_BOUNDARY_RE =
  /^(?:[›❯>](?:[\s\u00a0]|$)|■\s|▸\s|◦\s|○\s|…\s+\d+\s+more\s+actions|[\u2801-\u28ff]\s+|[·✢✳✶✻✽*]\s+|─{8,}\s*$|[●⏺]\s+[\w.:-]+\(|[●⏺]\s+API\s+Error:|[●⏺•]\s+(?:Ran|Running|Explored|Exploring|Called|Calling|Edited|Editing|Read|Reading|Searched|Searching|Updated|Updating|Listed|Listing|Waited|Waiting|Created|Deleted|Patched|Wrote|Writing|Checked|Checking|Proposed Plan|Working|Queued)\b)/

const BULLET_REPLY_RE = /^([•●⏺]) (.*)$/
const TOOL_OUTPUT_LINE_RE = /^[ \t]*(?:└|⎿|Ran\s+\d+\s+shell\s+commands?\b)/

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
 *  composer box is present near the bottom (e.g. full-screen dialogs or alternate-screen apps). */
function bodyAboveComposer(lines: string[]): string[] | null {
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
  // Trim trailing blank lines, spinners, status lines, tips, and queued message previews above the composer.
  while (body.length > 0) {
    const last = body[body.length - 1]!
    if (!last.trim() || BRAILLE_SPINNER_RE.test(last) || CLAUDE_SPINNER_RE.test(last) || TRAILING_CHROME_RE.test(last)) {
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
  return body.length > 0 ? body : null
}

function deindent(lines: string[]): string {
  const out = lines.map((line) => (line.startsWith('  ') ? line.slice(2) : line))
  while (out.length > 0 && !out[0]!.trim()) out.shift()
  while (out.length > 0 && !out[out.length - 1]!.trim()) out.pop()
  return out.join('\n')
}

function extractLastBlock(body: string[]): string | null {
  // Never surface active confirmation/question dialogs as streaming prose.
  const tailSlice = body.slice(-12)
  if (tailSlice.some((line) => DIALOG_RE.test(line))) return null

  for (let i = body.length - 1; i >= 0; i--) {
    const line = body[i]!
    if (!line.trim()) continue
    // Continuation lines are indented (or inside markdown blocks); only column-0 lines start a new block.
    if (/^[ \t]/.test(line)) continue

    if (NON_REPLY_BOUNDARY_RE.test(line)) {
      // Lines below this boundary: only treat as an un-bulleted reply (e.g. Antigravity prose below
      // `○ Thought for …` or `● Ran …`) when separated by a blank line and not tool output (`└` / `⎿`).
      const below = body.slice(i + 1)
      const firstNonBlank = below.findIndex((l) => l.trim().length > 0)
      if (firstNonBlank <= 0) return null
      const rest = below.slice(firstNonBlank)
      if (rest.some((l) => TOOL_OUTPUT_LINE_RE.test(l) || DIALOG_RE.test(l))) return null
      const text = deindent(rest)
      return text || null
    }

    const bullet = BULLET_REPLY_RE.exec(line)
    if (bullet) {
      const rest = [bullet[2]!, ...body.slice(i + 1)]
      const text = deindent(rest)
      return text || null
    }
  }

  // Long streaming reply whose opening line has scrolled past the top of the buffer: require at least one
  // indented prose line and no tool-output markers.
  if (body.some((l) => TOOL_OUTPUT_LINE_RE.test(l))) return null
  if (!body.some((l) => l.startsWith('  ') && l.trim().length > 0)) return null
  const text = deindent(body)
  return text || null
}

function alreadyInItems(candidate: string, items: readonly ConversationItem[], outgoing: readonly string[] = []): boolean {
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
 * Extracts an in-progress assistant reply currently streaming on the terminal screen when the agent's
 * transcript file has not yet flushed that reply. Returns null when the agent is thinking, running a
 * tool, showing a dialog, or when the visible reply is already present in `items`.
 */
export function extractStreamingReply(
  ansi: string | undefined,
  items: readonly ConversationItem[],
  outgoing: readonly string[] = [],
): string | null {
  if (!ansi) return null
  const plain = stripAnsi(ansi)
  // Inspect only the tail of the scrollback so extraction stays O(1) even on long terminal histories.
  const allLines = plain.split('\n')
  const tail = allLines.length > 200 ? allLines.slice(-200) : allLines
  const body = bodyAboveComposer(tail)
  if (!body) return null
  const candidate = extractLastBlock(body)
  if (!candidate) return null
  if (alreadyInItems(candidate, items, outgoing)) return null
  return candidate
}
