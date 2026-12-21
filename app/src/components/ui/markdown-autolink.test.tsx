import { render } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Markdown } from './markdown'

it('stops bold autolinks before CJK punctuation without swallowing closing asterisks', () => {
  const { container } = render(<Markdown>{'对应上游 PR 是：**https://example.com/acme/repo/pull/23**（分支说明）'}</Markdown>)
  const strong = container.querySelector('strong')
  expect(strong).not.toBeNull()
  const link = strong!.querySelector('a')
  expect(link).not.toBeNull()
  expect(link).toHaveAttribute('href', 'https://example.com/acme/repo/pull/23')
  expect(link).toHaveTextContent('https://example.com/acme/repo/pull/23')
  expect(container.textContent).toBe('对应上游 PR 是：https://example.com/acme/repo/pull/23（分支说明）')
})

it('stops bare protocol and www autolinks before CJK punctuation and strikethrough, keeping mixed paths', () => {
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
    { href: 'https://example.com/c%E4%B8%AD%E6%96%87', text: 'https://example.com/c中文' },
  ])
  expect(container.querySelector('del a')).toHaveAttribute('href', 'https://example.com/old')
})

it('preserves ASCII balanced parentheses, explicit CJK markdown links, and code spans', () => {
  const { container } = render(
    <Markdown>
      {'See https://example.com/wiki/Foo_(bar) and [中文文档](https://example.com/中文) and `**https://example.com**（代码）`.'}
    </Markdown>,
  )
  const links = [...container.querySelectorAll('a')].map((a) => ({ href: a.getAttribute('href'), text: a.textContent }))
  expect(links).toEqual([
    { href: 'https://example.com/wiki/Foo_(bar)', text: 'https://example.com/wiki/Foo_(bar)' },
    { href: 'https://example.com/%E4%B8%AD%E6%96%87', text: '中文文档' },
  ])
  expect(container.querySelector('code')).toHaveTextContent('**https://example.com**（代码）')
})

it('keeps Unicode domains, paths, queries, fragments and escaped punctuation intact', () => {
  const urls = [
    'https://例子.example/文書/한글',
    'https://example.com/甲（乙）/次',
    'https://example.com/第２章（改訂）',
    'https://example.com/中文，标题',
    'https://example.com，other.example',
    'https://example.com，other.example/文档',
    'https://example.com，www.other.example/文档',
    'https://example.com/doc，https://other.example，more.example/path',
    'https://example.com/a?q=你好，世界#結果',
    'https://example.com/a#第１節（重要）',
    'https://example.com/a?q=甲，https://other.example/b',
    'https://example.com/a#甲，https://other.example/b',
    'https://example.com，注@other.example/path',
    'https://例子。测试/文档',
    'https://example.com。例子.example',
    'https://example.com/a，https://例子。测试/文档',
    'www.example.com。例子.example/文档',
    'https://example.com/a\\，b',
    'https://example.com/a_b~x',
  ]
  const { container } = render(<Markdown>{urls.join(' ')}</Markdown>)
  const links = [...container.querySelectorAll('a')]
  expect(links.map((a) => a.textContent)).toEqual(urls)
  expect(links.map((a) => a.getAttribute('href'))).toEqual(urls.map((url) => encodeURI(url.startsWith('www.') ? 'http://' + url : url)))
})

it('does not split explicit links, angle autolinks, references, rich labels or fenced code', () => {
  const url = 'https://example.com/a（注）'
  const text = `[${url}](${url}) <${url}> [**文档**](${url}) [${url}][doc]\n\n[doc]: ${url}\n\n\`\`\`\n**${url}**\n\`\`\``
  const { container } = render(<Markdown>{text}</Markdown>)
  const links = [...container.querySelectorAll('a')]
  expect(links.map((a) => a.getAttribute('href'))).toEqual(Array(4).fill(encodeURI(url)))
  expect(links.map((a) => a.textContent)).toEqual([url, url, '文档', url])
  expect(links[2]?.querySelector('strong')).toHaveTextContent('文档')
  expect(container.querySelector('code')).toHaveTextContent('**' + url + '**')
})

it('keeps streaming delimited links intact after astral characters and respects escaped openers', () => {
  const url = 'https://example.com/文本'
  const { container, rerender } = render(<Markdown>{'📚 **' + url + '**'}</Markdown>)
  for (const suffix of ['', '（', '（说明）', '中文']) {
    rerender(<Markdown>{'📚 **' + url + '**' + suffix}</Markdown>)
    expect(container.querySelector('strong a')).toHaveAttribute('href', encodeURI(url))
    expect(container.textContent).toBe('📚 ' + url + suffix)
  }
  rerender(<Markdown>{'\\**' + url + '**（原文）'}</Markdown>)
  expect(container.querySelector('strong')).toBeNull()
  expect(container.textContent).toBe('**' + url + '**（原文）')
})
