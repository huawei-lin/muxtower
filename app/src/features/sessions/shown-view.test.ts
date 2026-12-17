import { beforeEach, expect, it } from 'vitest'
import { shownView, useSessionViews } from './store'

const both = { screen: true, conversation: true }

beforeEach(() => useSessionViews.setState({ views: {} }))

it('a session with a conversation opens on it unless the owner left it on its terminal', () => {
  expect(shownView(undefined, both)).toBe('conversation')
  expect(shownView('terminal', both)).toBe('terminal')
  expect(shownView('conversation', both)).toBe('conversation')
})

it('a session shows what it has: its terminal with no conversation, its conversation with no screen', () => {
  expect(shownView(undefined, { screen: true, conversation: false })).toBe('terminal')
  expect(shownView('conversation', { screen: true, conversation: false })).toBe('terminal')
  expect(shownView('terminal', { screen: false, conversation: true })).toBe('conversation')
})

it('a choice made on one session never carries over to another', () => {
  useSessionViews.getState().setView('d/a', 'terminal')
  const { views } = useSessionViews.getState()
  expect(shownView(views['d/a'], both)).toBe('terminal')
  expect(shownView(views['d/b'], both)).toBe('conversation') // never chosen: its conversation
})
