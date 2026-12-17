const MAX_LINES = 12
const MAX_CHARS = 1200
// What a terminal draws around and inside its boxes, plus invisible edge struts (e.g. KaTeX U+200B): not part of what was said.
const FRAME = /^[\s\u200b\u2060\ufeff│┃║|╭╮╰╯┌┐└┘├┤─━═]+|[\s\u200b\u2060\ufeff│┃║|╭╮╰╯┌┐└┘├┤─━═]+$/g

/** A selection as a quote: each line without a terminal's frame around it, runs of blank lines as one,
 *  and a long one cut short (`…`). Empty when nothing is left. */
export function quoteOf(selected: string): string {
  const lines = selected
    .replace(/\r/g, '')
    .split('\n')
    .map((line) => line.replace(FRAME, ''))
    .filter((line, i, all) => line || (i > 0 && all[i - 1]))
  while (lines.length && !lines.at(-1)) lines.pop()
  let quote = lines.slice(0, MAX_LINES).join('\n')
  if (quote.length > MAX_CHARS) quote = quote.slice(0, MAX_CHARS).trimEnd()
  return quote && (lines.length > MAX_LINES || quote.length < lines.join('\n').length) ? `${quote} …` : quote
}
