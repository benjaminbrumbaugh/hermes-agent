import { describe, expect, it } from 'vitest'

import type { ChatMessage, ChatMessagePart } from '@/lib/chat-messages'

import { preserveLocalPendingTurnMessages } from './utils'

const msg = (id: string, role: ChatMessage['role'], text: string, extra: Partial<ChatMessage> = {}): ChatMessage =>
  ({ id, role, parts: [{ type: 'text', text }], ...extra }) as ChatMessage

// A live assistant row carrying the structure the gateway's text-only inflight
// snapshot cannot: reasoning and tool calls, with or without any text yet.
const streamingMsg = (id: string, text: string, extra: Partial<ChatMessage> = {}): ChatMessage =>
  ({
    id,
    role: 'assistant',
    parts: [
      { type: 'reasoning', text: 'planning' },
      { type: 'tool-call', toolCallId: 'call-1', toolName: 'terminal', result: 'done' },
      ...(text ? [{ type: 'text', text } as ChatMessagePart] : [])
    ],
    pending: true,
    ...extra
  }) as ChatMessage

describe('settled folded-turn hydration', () => {
  // Hydration folds a tool-using turn's rows (interim commentary + tool calls +
  // final answer) into ONE assistant row, while each `message.interim` seals
  // the live bubble and the next content mints a fresh `assistant-stream-*`
  // row — so the live state carries N assistant rows against 1 committed row.
  // The trailing rows pair with no ordinal, the folded row's joined text never
  // equals any single bubble's text, and the settled final answer of the
  // PREVIOUS turn fell through to `preserved.push`: re-rendered at the bottom,
  // under the newest prompt, where the newest reply belonged. Reopening the
  // session re-hydrated from scratch and hid the bug.
  it('drops settled stream rows whose text the folded authoritative turn carries as text parts', () => {
    const interimA = 'Reading the update log first.'
    const interimB = 'The plist is stale; regenerating it.'
    const finalText = 'The update succeeded — long analysis follows.'

    const previous = [
      msg('1-user', 'user', 'did the update land?'),
      streamingMsg('assistant-stream-a', interimA, { pending: false, interim: true }),
      streamingMsg('assistant-stream-b', interimB, { pending: false, interim: true }),
      streamingMsg('assistant-stream-c', finalText, { pending: false, durationS: 265.8 }),
      msg('user-optimistic', 'user', 'You can run those'),
      streamingMsg('assistant-stream-d', 'Done.', { pending: false })
    ]

    const folded: ChatMessage = {
      id: '2-assistant',
      role: 'assistant',
      parts: [
        { type: 'text', text: interimA },
        { type: 'tool-call', toolCallId: 'call-1', toolName: 'terminal', result: 'done' },
        { type: 'text', text: interimB },
        { type: 'tool-call', toolCallId: 'call-2', toolName: 'terminal', result: 'done' },
        { type: 'text', text: finalText }
      ]
    } as ChatMessage

    const next = [
      msg('1-user', 'user', 'did the update land?'),
      folded,
      msg('3-user', 'user', 'You can run those'),
      { ...streamingMsg('4-assistant', 'Done.'), pending: false }
    ]

    expect(preserveLocalPendingTurnMessages(next, previous).map(message => message.id)).toEqual([
      '1-user',
      '2-assistant',
      '3-user',
      '4-assistant'
    ])
  })

  // The text-part match is scoped to the settled row's own user occurrence:
  // the same short answer under a NEWER prompt is a fresh reply history has
  // not stored yet, even when an older folded row carries that exact text.
  it('keeps a settled stream row under a later prompt even when an older fold carries its text', () => {
    const folded: ChatMessage = {
      id: '2-assistant',
      role: 'assistant',
      parts: [
        { type: 'text', text: 'Checking.' },
        { type: 'tool-call', toolCallId: 'call-1', toolName: 'terminal', result: 'ok' },
        { type: 'text', text: 'Done.' }
      ]
    } as ChatMessage

    const next = [msg('1-user', 'user', 'first'), folded, msg('3-user', 'user', 'again')]
    const previous = [...next, streamingMsg('assistant-stream-later', 'Done.', { pending: false })]

    expect(preserveLocalPendingTurnMessages(next, previous).map(message => message.id)).toContain(
      'assistant-stream-later'
    )
  })
})
