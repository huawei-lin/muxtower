import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Markdown, MarkdownLinkContext } from './markdown'
import { localLinkPath, parseLocalLink, resolveRelativePath, slugifyHeading } from './markdown-link'

describe('localLinkPath and parseLocalLink', () => {
  it('normalizes file:/// URIs, editor URIs, colon line ranges, and anchors while ignoring external schemes', () => {
    expect(localLinkPath('file:///srv/docs/plan.md')).toBe('/srv/docs/plan.md')
    expect(parseLocalLink('file:///srv/docs/plan.md#L5-L42')).toEqual({
      href: 'file:///srv/docs/plan.md#L5-L42',
      path: '/srv/docs/plan.md',
      line: 5,
      endLine: 42,
      anchor: undefined,
    })
    expect(parseLocalLink('file://localhost/srv/docs/plan.md#32-%E7%A6%BB%E7%BA%BF')).toEqual({
      href: 'file://localhost/srv/docs/plan.md#32-%E7%A6%BB%E7%BA%BF',
      path: '/srv/docs/plan.md',
      line: undefined,
      endLine: undefined,
      anchor: '32-离线',
    })
    expect(parseLocalLink('plan.md:5-42')).toEqual({
      href: 'plan.md:5-42',
      path: 'plan.md',
      line: 5,
      endLine: 42,
      anchor: undefined,
    })
    expect(parseLocalLink('/srv/docs/plan.md:120:4')).toEqual({
      href: '/srv/docs/plan.md:120:4',
      path: '/srv/docs/plan.md',
      line: 120,
      endLine: undefined,
      anchor: undefined,
    })
    expect(parseLocalLink('vscode://file/srv/docs/plan.md:12')).toEqual({
      href: 'vscode://file/srv/docs/plan.md:12',
      path: '/srv/docs/plan.md',
      line: 12,
      endLine: undefined,
      anchor: undefined,
    })
    expect(localLinkPath('file:///srv/my%20doc.md?v=1#top')).toBe('/srv/my doc.md')
    expect(localLinkPath('~/notes/todo.md#items')).toBe('~/notes/todo.md')
    expect(localLinkPath('docs/guide.md')).toBe('docs/guide.md')
    expect(localLinkPath('https://example.com/a.md')).toBeNull()
    expect(localLinkPath('http://example.com/a.md')).toBeNull()
    expect(localLinkPath('mailto:user@example.com')).toBeNull()
    expect(localLinkPath('tel:123456')).toBeNull()
    expect(localLinkPath('javascript:alert(1)')).toBeNull()
    expect(localLinkPath('#heading')).toBeNull()
    expect(localLinkPath('//example.com/a.md')).toBeNull()
  })

  it('slugifies Unicode headings and resolves relative paths cleanly', () => {
    expect(slugifyHeading('3.2 离线 Patch-Delta 索引与原子微集合')).toBe('32-离线-patch-delta-索引与原子微集合')
    expect(resolveRelativePath('/srv/docs/plan.md', './other.md')).toBe('/srv/docs/other.md')
    expect(resolveRelativePath('/srv/docs/sub/plan.md', '../root.md')).toBe('/srv/docs/root.md')
    expect(resolveRelativePath('/srv/docs/plan.md', '/abs/x.md')).toBe('/abs/x.md')
  })
})

describe('MarkdownLink', () => {
  it('opens local file:///, colon line-range, anchor, and relative links via MarkdownLinkContext while keeping external links as anchors', () => {
    const onOpen = vi.fn()
    render(
      <MarkdownLinkContext.Provider value={onOpen}>
        <Markdown>
          {
            'See [plan.md](file:///srv/docs/plan.md#L1-L5), [L5-L42](plan.md:5-42), [3.2 节](#32-离线), [guide](docs/guide.md), and [site](https://example.com).'
          }
        </Markdown>
      </MarkdownLinkContext.Provider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
    expect(onOpen).toHaveBeenCalledWith({
      href: 'file:///srv/docs/plan.md#L1-L5',
      path: '/srv/docs/plan.md',
      line: 1,
      endLine: 5,
      anchor: undefined,
    })

    fireEvent.click(screen.getByRole('button', { name: 'L5-L42' }))
    expect(onOpen).toHaveBeenCalledWith({
      href: 'plan.md:5-42',
      path: 'plan.md',
      line: 5,
      endLine: 42,
      anchor: undefined,
    })

    fireEvent.click(screen.getByRole('link', { name: '3.2 节' }))
    expect(onOpen).toHaveBeenCalledWith({
      href: '#32-%E7%A6%BB%E7%BA%BF',
      path: '',
      anchor: '32-离线',
    })

    fireEvent.click(screen.getByRole('button', { name: 'guide' }))
    expect(onOpen).toHaveBeenCalledWith({
      href: 'docs/guide.md',
      path: 'docs/guide.md',
      line: undefined,
      endLine: undefined,
      anchor: undefined,
    })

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
