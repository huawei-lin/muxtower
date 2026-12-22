import { describe, expect, it } from 'vitest'
import { heldLine } from './held'

describe('heldLine', () => {
  it('words each reason itself, by the receiver’s name', () => {
    expect(heldLine({ status: 'held', held_reason: 'input_box' }, 'worker')).toBe(
      'worker’s input box holds text (a draft or a message not sent): the task goes once it is empty.',
    )
    expect(heldLine({ status: 'held', held_reason: 'input_box' }, 'worker', true)).toBe(
      'worker’s input box holds a message typed but not sent: the task goes once that is sent or cleared.',
    )
    expect(heldLine({ status: 'held', held_reason: 'prompt' }, 'worker')).toBe(
      'worker is waiting on you (a prompt): the task goes once that is answered.',
    )
    expect(heldLine({ status: 'held', held_reason: 'input_disabled' }, 'worker')).toBe(
      'worker’s input box takes no messages now (its terminal shows a sub-agent, or something to answer or wait for): the task goes once it does.',
    )
    expect(heldLine({ status: 'held', held_reason: 'error' }, 'worker')).toBe(
      'worker’s last turn failed: the task goes once its error has passed.',
    )
    expect(heldLine({ status: 'held', held_reason: 'fresh_start' }, 'worker')).toBe(
      'worker is starting fresh: the task goes once its new conversation has its handover.',
    )
  })

  it('says nothing without a reason, or once the task is no longer held', () => {
    expect(heldLine({ status: 'held', held_reason: null }, 'worker')).toBeNull()
    expect(heldLine({ status: 'held' }, 'worker')).toBeNull()
    expect(heldLine({ status: 'delivered', held_reason: 'input_box' }, 'worker')).toBeNull()
  })
})
