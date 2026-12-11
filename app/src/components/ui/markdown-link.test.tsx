import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Markdown, MarkdownLinkContext } from './markdown'
import { localLinkPath } from './markdown-link'

describe('localLinkPath', () => {
  it('normalizes file:/// URIs and local paths while ignoring external and anchor links', () => {
    expect(localLinkPath('file:///srv/docs/plan.md')).toBe('/srv/docs/plan.md')
    expect(localLinkPath('file:///srv/docs/plan.md#L10-L20')).toBe('/srv/docs/plan.md')
    expect(localLinkPath('file:///srv/my%20doc.md?v=1#top')).toBe('/srv/my doc.md')
    expect(localLinkPath('~/notes/todo.md#items')).toBe('~/notes/todo.md')
    expect(localLinkPath('docs/guide.md')).toBe('docs/guide.md')
    expect(localLinkPath('https://example.com/a.md')).toBeNull()
    expect(localLinkPath('http://example.com/a.md')).toBeNull()
    expect(localLinkPath('mailto:user@example.com')).toBeNull()
    expect(localLinkPath('javascript:alert(1)')).toBeNull()
    expect(localLinkPath('#heading')).toBeNull()
    expect(localLinkPath('//example.com/a.md')).toBeNull()
  })
})

describe('MarkdownLink', () => {
  it('opens local file:/// and relative links via MarkdownLinkContext while keeping external links as anchors', () => {
    const onOpen = vi.fn()
    render(
      <MarkdownLinkContext.Provider value={onOpen}>
        <Markdown>{'See [plan.md](file:///srv/docs/plan.md#L1-L5), [guide](docs/guide.md), and [site](https://example.com).'}</Markdown>
      </MarkdownLinkContext.Provider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
    expect(onOpen).toHaveBeenCalledWith({ href: 'file:///srv/docs/plan.md#L1-L5', path: '/srv/docs/plan.md' })

    fireEvent.click(screen.getByRole('button', { name: 'guide' }))
    expect(onOpen).toHaveBeenCalledWith({ href: 'docs/guide.md', path: 'docs/guide.md' })

    const external = screen.getByRole('link', { name: 'site' })
    expect(external.getAttribute('href')).toBe('https://example.com')
    expect(external.getAttribute('target')).toBe('_blank')
  })

  it('renders local links quietly when no handler is provided and still blocks javascript: URLs', () => {
    render(<Markdown>{'Read [notes.md](file:///srv/notes.md) or [bad](javascript:alert(1)).'}</Markdown>)
    expect(screen.queryByRole('link', { name: 'notes.md' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'notes.md' })).toBeNull()
    expect(screen.getByText('notes.md').getAttribute('title')).toBe('/srv/notes.md')
    const bad = screen.getByText('bad')
    expect(bad.getAttribute('href')).not.toContain('javascript:')
  })
})
