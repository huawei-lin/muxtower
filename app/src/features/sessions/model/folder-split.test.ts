import { describe, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { belongingsOf } from './belongs'
import { distinguishingParts, folderLeast, folderSplitsOf, FOLDER_KEEPS, wholeName } from './folder-split'
import { folderOf, type SessionEntry } from './facets'

const split = (names: string[]) => Object.fromEntries([...distinguishingParts(names)].map(([n, s]) => [n, `${s.head}|${s.tail}`]))

describe('distinguishingParts: the part of a folder name its siblings do not share', () => {
  it('worktrees beside their main checkout: the main one whole, each worktree after what it shares', () => {
    expect(split(['acme-web', 'acme-web-logo-prompt', 'acme-web-conv-select'])).toEqual({
      'acme-web': '|acme-web',
      'acme-web-logo-prompt': 'acme-web-|logo-prompt',
      'acme-web-conv-select': 'acme-web-|conv-select',
    })
  })

  it('cuts after the longest run shared with any sibling', () => {
    expect(split(['acme-web-logo-prompt', 'acme-web-logo-fix', 'acme-web-pricing'])).toEqual({
      'acme-web-logo-prompt': 'acme-web-logo-|prompt',
      'acme-web-logo-fix': 'acme-web-logo-|fix',
      'acme-web-pricing': 'acme-web-|pricing',
    })
  })

  it('never inside a word: a run shared past a separator is cut back to it', () => {
    expect(split(['acme-config', 'acme-conv'])).toEqual({ 'acme-config': 'acme-|config', 'acme-conv': 'acme-|conv' })
  })

  it('every separator: "-", "_", ".", "/", a space', () => {
    expect(split(['site_a_draft', 'site_a_final'])).toEqual({ site_a_draft: 'site_a_|draft', site_a_final: 'site_a_|final' })
    expect(split(['docs.v1.old', 'docs.v1.new'])).toEqual({ 'docs.v1.old': 'docs.v1.|old', 'docs.v1.new': 'docs.v1.|new' })
    expect(split(['team a/one', 'team a/two'])).toEqual({ 'team a/one': 'team a/|one', 'team a/two': 'team a/|two' })
    expect(split(['plan notes', 'plan drafts'])).toEqual({ 'plan notes': 'plan |notes', 'plan drafts': 'plan |drafts' })
  })

  it('no separator in what they share: both whole', () => {
    expect(split(['project', 'projectwt'])).toEqual({ project: '|project', projectwt: '|projectwt' })
  })

  it('alone, or the same as every sibling: whole', () => {
    expect(split(['acme-web-logo-prompt'])).toEqual({ 'acme-web-logo-prompt': '|acme-web-logo-prompt' })
    expect(split(['acme-web', 'acme-web', 'acme-web'])).toEqual({ 'acme-web': '|acme-web' })
    expect(split([])).toEqual({})
  })

  it('identical names among others count once', () => {
    expect(split(['acme-web-a1', 'acme-web-a1', 'acme-web-b2'])).toEqual({ 'acme-web-a1': 'acme-web-|a1', 'acme-web-b2': 'acme-web-|b2' })
  })

  it('a sibling sharing nothing changes nothing for the others', () => {
    expect(split(['acme-web', 'acme-web-wt', 'notes'])).toEqual({ 'acme-web': '|acme-web', 'acme-web-wt': 'acme-web-|wt', notes: '|notes' })
  })

  it('a shared run too short to be worth its ellipsis is kept', () => {
    expect(split(['a-x', 'a-y'])).toEqual({ 'a-x': '|a-x', 'a-y': '|a-y' })
    expect(split(['ab-x', 'ab-y'])).toEqual({ 'ab-x': 'ab-|x', 'ab-y': 'ab-|y' })
  })

  it('the tail never starts with a separator, and never is empty', () => {
    expect(split(['acme--one', 'acme--two'])).toEqual({ 'acme--one': 'acme--|one', 'acme--two': 'acme--|two' })
    expect(split(['acme-', 'acme-x'])).toEqual({ 'acme-': '|acme-', 'acme-x': 'acme-|x' })
  })

  it('CJK names: cut at a separator, kept whole without one', () => {
    expect(split(['项目-前端', '项目-后端'])).toEqual({ '项目-前端': '项目-|前端', '项目-后端': '项目-|后端' })
    expect(split(['项目甲', '项目乙'])).toEqual({ 项目甲: '|项目甲', 项目乙: '|项目乙' })
  })

  it('very long names', () => {
    const stem = 'acme-' + 'very-long-part-'.repeat(8)
    const parts = distinguishingParts([`${stem}one`, `${stem}two`])
    expect(parts.get(`${stem}one`)).toEqual({ head: stem, tail: 'one' })
  })
})

describe('folderLeast: the least a folder keeps in view', () => {
  it('its icon, the head’s ellipsis, its first characters and the tail’s ellipsis', () => {
    expect(FOLDER_KEEPS).toBe(5)
    expect(folderLeast({ head: 'acme-web-', tail: 'logo-prompt' })).toBe(1 + 2 * 0.75 + 5 * 0.5)
    expect(folderLeast(wholeName('acme-web-logo-prompt'))).toBe(1 + 0.75 + 5 * 0.5)
  })

  it('a short name is never cut: all of it, no ellipsis of its own', () => {
    expect(folderLeast({ head: 'acme-web-', tail: 'wt' })).toBe(1 + 0.75 + 2 * 0.5)
    expect(folderLeast(wholeName('notes'))).toBe(1 + 5 * 0.5)
  })

  it('a wide character counts as two', () => {
    expect(folderLeast(wholeName('项目甲乙丙丁戊'))).toBe(1 + 0.75 + 10 * 0.5)
  })
})

describe('folderSplitsOf: siblings are the folders of one project', () => {
  const entry = (id: string, cwd: string, project: string | null): SessionEntry =>
    ({
      key: id,
      daemon: { id: 'd', name: 'd', url: 'http://127.0.0.1', token: 't' },
      session: wholeSession({ id, name: id, cwd, project, project_source: project ? 'set' : null, git: null }),
    }) as SessionEntry

  it('splits within a project, not across projects; a session in Other or with no folder has none', () => {
    const entries = [
      entry('a', '/home/dev/code/acme-web', 'acme/web'),
      entry('b', '/home/dev/code/acme-web-logo', 'acme/web'),
      entry('c', '/home/dev/code/acme-web-docs', 'acme/docs'),
      entry('d', '', 'acme/web'),
    ]
    const of = folderSplitsOf(entries, belongingsOf(entries))
    expect(of(entries[0]!)).toEqual({ head: '', tail: 'acme-web' })
    expect(of(entries[1]!)).toEqual({ head: 'acme-web-', tail: 'logo' })
    expect(of(entries[2]!)).toEqual({ head: '', tail: 'acme-web-docs' }) // alone in its project
    expect(of(entries[3]!)).toBeNull()
  })

  it('one lookup per list and its belongings; other belongings, another lookup', () => {
    const entries = [entry('a', '/home/dev/code/acme-web', 'acme/web'), entry('b', '/home/dev/code/acme-web-logo', 'acme/web')]
    const places = belongingsOf(entries)
    expect(folderSplitsOf(entries, places)).toBe(folderSplitsOf(entries, places))
    // The same list placed otherwise (each in a folder of its own): split anew, not the cached lookup.
    const apart: typeof places = (e) => ({ kind: 'folder', name: folderOf(e.session)! })
    expect(folderSplitsOf(entries, apart)).not.toBe(folderSplitsOf(entries, places))
    expect(folderSplitsOf(entries, apart)(entries[1]!)).toEqual({ head: '', tail: 'acme-web-logo' })
  })
})
