import { describe, expect, it } from 'vitest'
import { isSlashCommand } from './slash-command'

// The same rule as the daemon's (`slash/syntax.py`): only the text's start counts, after whitespace and format characters.
describe('isSlashCommand', () => {
  it.each([
    '/compact',
    '/model opus',
    '  /clear',
    '\n\t/compact',
    '/compact\nkeep the plan',
    '/plugin:run x',
    '\ufeff/login',
    '\u200b\u2060 /login',
  ])('takes %j for a command', (text) => expect(isSlashCommand(text)).toBe(true))

  it.each([
    'looks good\n/login',
    'Here is the change:\n+/**\n+ * Retries a request.\n+ */\n/srv/build/out.log',
    '/srv/x is ready',
    'see /srv/x',
    'a/b',
    '//',
    '/',
    '',
  ])('takes %j for prose', (text) => expect(isSlashCommand(text)).toBe(false))
})
