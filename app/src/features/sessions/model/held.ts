import type { TeamTask } from '@/lib/api/types'

/**
 * Why a held task waits, worded here from its `held_reason` (the daemon's `held_note` is English for agents):
 * its receiver waits on the owner, or its input box holds text, then said to be a message typed but not sent
 * when the receiver shows one (`Session.unsent`), or takes no message now, or its last turn failed, or it is starting fresh. Null: not held, or no reason known.
 */
export function heldLine(task: Pick<TeamTask, 'status' | 'held_reason'>, name: string, unsent = false): string | null {
  if (task.status !== 'held') return null
  switch (task.held_reason) {
    case 'prompt':
      return `${name} is waiting on you (a prompt): the task goes once that is answered.`
    case 'input_box':
      return unsent
        ? `${name}’s input box holds a message typed but not sent: the task goes once that is sent or cleared.`
        : `${name}’s input box holds text (a draft or a message not sent): the task goes once it is empty.`
    case 'input_disabled':
      return `${name}’s input box takes no messages now (its terminal shows a sub-agent, or something to answer or wait for): the task goes once it does.`
    case 'error':
      return `${name}’s last turn failed: the task goes once its error has passed.`
    case 'fresh_start':
      return `${name} is starting fresh: the task goes once its new conversation has its handover.`
    default:
      return null
  }
}
