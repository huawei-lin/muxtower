import type { components } from './schema'

type Schemas = components['schemas']
export type Session = Schemas['Session']
export type AgentState = Schemas['AgentState']
export type PendingAction = Schemas['PendingAction']
export type PendingQuestion = Schemas['PendingQuestion']
export type ConversationItem = Schemas['ConversationItem']
// What it sends: `encoding` and `changes` may be left out (whole screens and lists).
export type StreamSubscribe = Omit<Schemas['StreamSubscribe'], 'encoding' | 'changes'> &
  Partial<Pick<Schemas['StreamSubscribe'], 'encoding' | 'changes'>>
export type ServerFrame = Schemas['StreamSchema']['server']
