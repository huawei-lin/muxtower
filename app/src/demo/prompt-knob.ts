import type { PendingAction, Session } from '@/lib/api/types'

/** `?prompt=<kind>`: the shop-api session waits on a prompt of that kind (a permission, a single choice, a
 *  multi-select, a form of several questions), to see the docked prompt on each (e2e, screenshots). With
 *  `&later=<id>`, that session gets it, only when `window.muxtowerAsk()` is called (a prompt arriving while
 *  the owner types).
 *  Made-up text, some of it CJK, long enough to wrap. */
const OPTION = (label: string, description?: string) => ({ label, description: description ?? null, preview: null })

const PROMPTS: Record<string, PendingAction> = {
  permission: {
    state: 'needs_permission',
    tool_name: 'Bash',
    detail:
      'npm test -- payments --reporter=verbose --testNamePattern="退款 retries with backoff and keeps the idempotency key across attempts"',
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: "Yes, and don't ask again for npm test commands in this folder" },
      { key: '3', label: 'No, and tell Claude what to do differently' },
    ],
    recommended: '1',
    questions: [],
  },
  single: {
    state: 'needs_answer',
    tool_name: 'AskUserQuestion',
    detail: null,
    options: [],
    recommended: null,
    questions: [
      {
        header: 'Retry policy',
        question: 'How should a failed charge be retried? 支付失败后应该怎样重试？',
        multi_select: false,
        free_text: true,
        options: [
          OPTION(
            'Exponential backoff (recommended)',
            'Retry up to 3 times, waiting 200, 400 and 800 ms. 指数退避，最多重试三次，每次等待时间翻倍。',
          ),
          OPTION('Fixed delay', 'Retry up to 3 times, 500 ms apart. Simpler, but bursts of failures hit the provider together.'),
          OPTION('No retries', 'Fail at once and let the caller decide. 立即失败，由调用方决定是否重试。'),
        ],
      },
    ],
  },
  multi: {
    state: 'needs_answer',
    tool_name: 'AskUserQuestion',
    detail: null,
    options: [],
    recommended: null,
    questions: [
      {
        header: 'Test scope',
        question: 'Which suites should run before the commit? 提交前要跑哪些测试？',
        multi_select: true,
        free_text: true,
        options: [
          OPTION('Payments unit tests', '42 tests, about 8 s.'),
          OPTION('Refund integration tests', 'Needs the local database; about 40 s. 需要本地数据库。'),
          OPTION(
            'Checkout end-to-end',
            'Starts a browser and walks a whole order through checkout, including a declined card and a retried one; about 3 minutes.',
          ),
          OPTION('Lint and type check'),
        ],
      },
    ],
  },
  form: {
    state: 'needs_answer',
    tool_name: 'AskUserQuestion',
    detail: null,
    options: [],
    recommended: null,
    questions: [
      {
        header: 'Retry policy',
        question: 'How should a failed charge be retried?',
        multi_select: false,
        free_text: true,
        options: [
          OPTION('Exponential backoff', 'Retry up to 3 times, waiting 200, 400 and 800 ms.'),
          OPTION('Fixed delay', 'Retry up to 3 times, 500 ms apart.'),
          OPTION('No retries', 'Fail at once and let the caller decide.'),
        ],
      },
      {
        header: '幂等键',
        question: 'Where should the idempotency key come from? 幂等键从哪里生成？',
        multi_select: false,
        free_text: true,
        options: [
          OPTION(
            'The order id plus attempt group',
            'Stable across retries of one charge; a new charge for the same order gets a new group. 同一笔扣款的重试共用一个键。',
          ),
          OPTION('A random UUID per charge', 'Kept with the charge record so a retry reuses it.'),
        ],
      },
      {
        header: 'Tests',
        question: 'Which suites should run before the commit?',
        multi_select: true,
        free_text: true,
        options: [
          OPTION('Payments unit tests', '42 tests, about 8 s.'),
          OPTION('Refund integration tests', 'Needs the local database; about 40 s.'),
          OPTION('Checkout end-to-end', 'Starts a browser; about 3 minutes.'),
        ],
      },
    ],
  },
}

/** The fields `?prompt=<kind>` puts on its session, or none. */
export function promptKnob(query: URLSearchParams): { id: string; fields: Partial<Session> } | null {
  const pending = PROMPTS[query.get('prompt') ?? '']
  if (!pending) return null
  return {
    id: 'shop-api',
    fields: {
      state: pending.state,
      needs_attention: true,
      needs_you: true,
      pending: { ...pending, request_id: `demo-${query.get('prompt')}` },
    },
  }
}
