import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ChipButton, ComposerSize, ToolbarButton, ToolbarChip, ToolbarPill, ToolbarSlot } from './composer-toolbar'

beforeEach(() => vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })))
afterEach(() => vi.unstubAllGlobals())

function toolbar(size: 'md' | 'sm') {
  return render(
    <ComposerSize size={size}>
      <ToolbarButton aria-label="Show keys" />
      <ToolbarButton aria-label="Send" variant="primary" />
      <ToolbarPill>Send now</ToolbarPill>
      <ToolbarChip>
        <ChipButton>Live</ChipButton>
        <ChipButton icon aria-label="Pause" />
      </ToolbarChip>
    </ComposerSize>,
  )
}

it('every control is the toolbar’s one height: 40 px for a finger (md), 34 px with a mouse (sm), none its own', () => {
  for (const [size, square, height] of [
    ['md', 'size-10', 'h-10'],
    ['sm', 'size-[2.125rem]', 'h-[2.125rem]'],
  ] as const) {
    const { unmount } = toolbar(size)
    for (const name of ['Show keys', 'Send', 'Pause']) expect(screen.getByRole('button', { name }).className.split(' ')).toContain(square)
    for (const name of ['Send now', 'Live']) expect(screen.getByRole('button', { name }).className.split(' ')).toContain(height)
    expect(document.querySelector<HTMLElement>('[data-toolbar-control]:not(button)')!.className.split(' ')).toContain(height) // the chip
    unmount()
  }
})

it('icon buttons are one icon run (they abut under a finger); a filled one (Send), a pill and a chip keep the gap', () => {
  render(
    <>
      <ToolbarButton aria-label="Show keys" />
      <ToolbarButton aria-label="Hide keys" variant="secondary" />
      <ToolbarButton aria-label="Send" variant="primary" />
      <ToolbarPill>Send now</ToolbarPill>
      <ToolbarChip>Live</ToolbarChip>
      <ToolbarSlot present icon>
        <ToolbarButton aria-label="Turn Live on" />
      </ToolbarSlot>
      <ToolbarSlot present>
        <span>words</span>
      </ToolbarSlot>
    </>,
  )
  const run = (el: Element) => el.hasAttribute('data-toolbar-run')
  expect(run(screen.getByRole('button', { name: 'Show keys' }))).toBe(true)
  expect(run(screen.getByRole('button', { name: 'Hide keys' }))).toBe(true) // + with its panel open: stays in
  expect(run(screen.getByRole('button', { name: 'Send' }))).toBe(false)
  expect(run(screen.getByRole('button', { name: 'Send now' }))).toBe(false)
  expect(run(document.querySelector('[data-present]')!)).toBe(false) // the chip
  const slot = (inside: HTMLElement) => inside.parentElement!.parentElement! // the slot, around its inner box
  expect(run(slot(screen.getByRole('button', { name: 'Turn Live on' })))).toBe(true) // a slot holding an icon
  expect(run(slot(screen.getByText('words')))).toBe(false) // one holding words is not
})
