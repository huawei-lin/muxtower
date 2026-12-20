import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { FitLine, fitLayout, fitModes, type FitRank } from './fit-line'

// jsdom lays nothing out: each text's own width and the width it has (cut, and revealed) are given here, by its
// field's key.
const widths = vi.hoisted(() => ({
  natural: {} as Record<string, number>,
  inner: {} as Record<string, number>,
  revealed: {} as Record<string, number>,
}))
vi.mock('./layout-width', () => {
  const key = (el: Element) => el.closest('[data-field]')?.getAttribute('data-field') ?? ''
  return {
    naturalWidth: (el: Element) => widths.natural[key(el)] ?? 0,
    innerWidth: (el: Element) => (el.closest('[data-revealed]') ? widths.revealed : widths.inner)[key(el)] ?? 0,
    layoutWidth: () => 0,
  }
})

const RANKS: readonly FitRank[] = [
  { key: 'folder', least: 2 },
  { key: 'role', least: 1.25 },
]

describe('fitLayout: the order fields give way in, from the table', () => {
  it('the first to give way shrinks down to its least; the last never shrinks, capped at what the others leave', () => {
    const fit = fitLayout(['role', 'folder'], RANKS)
    expect(fit.folder).toEqual({ className: 'shrink-1000', style: { minWidth: '2rem' } })
    expect(fit.role).toEqual({ className: 'min-w-0 shrink-0', style: { maxWidth: 'calc(100% - 2.5rem)' } })
  })

  it('a field alone (no folder) is only capped at the line', () => {
    expect(fitLayout(['role'], RANKS).role).toEqual({ className: 'min-w-0 shrink-0', style: { maxWidth: '100%' } })
  })

  it('the order is the table’s, not the line’s', () => {
    const fit = fitLayout(['folder', 'role'], [...RANKS].reverse())
    expect(fit.role!.className).toBe('shrink-1000')
    expect(fit.folder!.className).toBe('min-w-0 shrink-0')
    expect(fit.folder!.style.maxWidth).toBe('calc(100% - 1.75rem)')
  })

  it('earlier fields shrink far faster than later ones; one the table leaves out gives way last', () => {
    const fit = fitLayout(
      ['a', 'b', 'c', 'x'],
      [
        { key: 'a', least: 1 },
        { key: 'b', least: 1 },
        { key: 'c', least: 1 },
      ],
    )
    expect(fit.a!.className).toBe('shrink-1000000')
    expect(fit.b!.className).toBe('shrink-1000000')
    expect(fit.c!.className).toBe('shrink-1000')
    expect(fit.x).toEqual({ className: 'min-w-0 shrink-0', style: { maxWidth: 'calc(100% - 4.5rem)' } })
  })
})

describe('fitModes', () => {
  it('all fit until one is revealed; then it is full and the others gone', () => {
    expect(fitModes(['role', 'folder'], null)).toEqual({ role: 'fit', folder: 'fit' })
    expect(fitModes(['role', 'folder'], 'folder')).toEqual({ role: 'gone', folder: 'full' })
    expect(fitModes(['role'], 'folder')).toEqual({ role: 'fit' }) // revealed field no longer there
  })
})

describe('FitLine', () => {
  beforeEach(() => {
    widths.natural = { role: 60, folder: 300 }
    widths.inner = { role: 60, folder: 120 }
    widths.revealed = { role: 60, folder: 240 }
  })

  const line = () =>
    render(
      <FitLine
        ranks={RANKS}
        fields={[
          { key: 'role', children: 'tech lead' },
          { key: 'folder', end: true, children: 'acme-launch-plan-worktree' },
        ]}
      />,
    )
  const field = (key: string) => document.querySelector<HTMLElement>(`[data-field="${key}"]`)!

  it('lays each field out by the table', () => {
    line()
    expect(field('folder').style.minWidth).toBe('2rem')
    expect(field('folder').className).toContain('shrink-1000')
    expect(field('role').style.maxWidth).toBe('calc(100% - 2.5rem)')
    expect(field('role').className).toContain('shrink-0')
  })

  it('a mouse on a cut field shows it whole, the others gone meanwhile; leaving puts the line back', () => {
    line()
    fireEvent.pointerOver(field('folder'), { pointerType: 'mouse' })
    expect(field('folder')).toHaveAttribute('data-revealed')
    expect(field('folder').className).toContain('shrink-0')
    expect(field('folder').style.minWidth).toBe('')
    expect(field('role')).toHaveAttribute('data-gone')
    expect(field('role').className).toContain('hidden')
    fireEvent.pointerOut(field('folder'), { pointerType: 'mouse' })
    expect(field('folder')).not.toHaveAttribute('data-revealed')
    expect(field('role')).not.toHaveAttribute('data-gone')
    expect(field('folder').style.minWidth).toBe('2rem')
  })

  it('a field that is whole is left as it is', () => {
    line()
    fireEvent.pointerOver(field('role'), { pointerType: 'mouse' })
    expect(field('role')).not.toHaveAttribute('data-revealed')
    expect(field('folder')).not.toHaveAttribute('data-gone')
  })

  it('a finger reveals nothing: the line keeps its cut layout', () => {
    line()
    fireEvent.pointerOver(field('folder'), { pointerType: 'touch' })
    expect(field('folder')).not.toHaveAttribute('data-revealed')
    expect(field('role')).not.toHaveAttribute('data-gone')
  })

  it('a field taking the keyboard’s focus is revealed as by the mouse, and put back on blur', () => {
    line()
    act(() => field('folder').dispatchEvent(new FocusEvent('focusin', { bubbles: true })))
    expect(field('folder')).toHaveAttribute('data-revealed')
    act(() => field('folder').dispatchEvent(new FocusEvent('focusout', { bubbles: true })))
    expect(field('folder')).not.toHaveAttribute('data-revealed')
  })

  it('still cut with the line to itself, its whole text shows in a tip as well; none once it fits', () => {
    line()
    fireEvent.pointerOver(field('folder'), { pointerType: 'mouse' })
    expect(screen.getByRole('tooltip')).toHaveTextContent('acme-launch-plan-worktree')
    fireEvent.pointerOut(field('folder'), { pointerType: 'mouse' })
    expect(screen.queryByRole('tooltip')).toBeNull()
    // Revealed, it has the room it needs: no tip.
    widths.revealed.folder = 300
    fireEvent.pointerOver(field('folder'), { pointerType: 'mouse' })
    expect(field('folder')).toHaveAttribute('data-revealed')
    expect(screen.queryByRole('tooltip')).toBeNull()
  })
})
