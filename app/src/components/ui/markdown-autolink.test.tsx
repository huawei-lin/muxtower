import { render } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Markdown } from './markdown'

it('stops bold autolinks before CJK punctuation without swallowing closing asterisks', () => {
  const { container } = render(<Markdown>{'对应上游 PR 是：**https://github.com/acme/repo/pull/23**（分支说明）'}</Markdown>)
  const strong = container.querySelector('strong')
  expect(strong).not.toBeNull()
  const link = strong!.querySelector('a')
  expect(link).not.toBeNull()
  expect(link).toHaveAttribute('href', 'https://github.com/acme/repo/pull/23')
  expect(link).toHaveTextContent('https://github.com/acme/repo/pull/23')
  expect(container.textContent).toBe('对应上游 PR 是：https://github.com/acme/repo/pull/23（分支说明）')
})

it('stops bare protocol and www autolinks before CJK punctuation, CJK text, and strikethrough', () => {
  const { container } = render(
    <Markdown>
      {'见 https://example.com/a（说明），以及（www.example.com/b）和 ~~https://example.com/old~~（旧）还有 https://example.com/c中文。'}
    </Markdown>,
  )
  const links = [...container.querySelectorAll('a')].map((a) => ({ href: a.getAttribute('href'), text: a.textContent }))
  expect(links).toEqual([
    { href: 'https://example.com/a', text: 'https://example.com/a' },
    { href: 'http://www.example.com/b', text: 'www.example.com/b' },
    { href: 'https://example.com/old', text: 'https://example.com/old' },
    { href: 'https://example.com/c', text: 'https://example.com/c' },
  ])
  expect(container.querySelector('del a')).toHaveAttribute('href', 'https://example.com/old')
})

it('preserves ASCII balanced parentheses, explicit CJK markdown links, and code spans', () => {
  const { container } = render(
    <Markdown>
      {'See https://en.wikipedia.org/wiki/Foo_(bar) and [中文文档](https://example.com/中文) and `**https://example.com**（代码）`.'}
    </Markdown>,
  )
  const links = [...container.querySelectorAll('a')].map((a) => ({ href: a.getAttribute('href'), text: a.textContent }))
  expect(links).toEqual([
    { href: 'https://en.wikipedia.org/wiki/Foo_(bar)', text: 'https://en.wikipedia.org/wiki/Foo_(bar)' },
    { href: 'https://example.com/%E4%B8%AD%E6%96%87', text: '中文文档' },
  ])
  expect(container.querySelector('code')).toHaveTextContent('**https://example.com**（代码）')
})
