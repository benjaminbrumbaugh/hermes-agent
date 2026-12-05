import { beforeEach, expect, it, vi } from 'vitest'

import type * as SessionBrief from '@/store/session-brief'
import type * as Todos from '@/store/todos'

const { refresh, restore } = vi.hoisted(() => ({ refresh: vi.fn(), restore: vi.fn() }))
vi.mock('@/store/session-brief', async importOriginal => ({
  ...(await importOriginal<typeof SessionBrief>()),
  refreshSessionBrief: refresh
}))
vi.mock('@/store/todos', async importOriginal => ({
  ...(await importOriginal<typeof Todos>()),
  restoreSessionTodosFromSnapshot: restore
}))

import { restoreSessionProjections } from './restore-session-projections'
import { activationTurnAdvanced } from './resume-reconcile'

beforeEach(() => vi.clearAllMocks())

it('restores both sidebar projections for the correct runtime/stored pair and normalizes the turn clock', () => {
  const todos = { items: [] }
  expect(restoreSessionProjections('runtime', 'stored', { todo_state: todos, turn_started_at: 12 }, true)).toBe(12_000)
  expect(restore).toHaveBeenCalledWith('runtime', todos, true)
  expect(refresh).toHaveBeenCalledWith('runtime', 'stored')
  expect(restoreSessionProjections('runtime', 'stored', { turn_started_at: -1 }, false)).toBeNull()
})

it('only protects a turn that is still busy and advanced beyond the activation baseline', () => {
  const baseline = { turnLive: false, turnStartedAt: 1 }
  expect(activationTurnAdvanced(undefined, baseline)).toBe(false)
  expect(activationTurnAdvanced({ busy: false, turnLive: true, turnStartedAt: 2 }, baseline)).toBe(false)
  expect(activationTurnAdvanced({ busy: true, turnLive: false, turnStartedAt: 1 }, baseline)).toBe(false)
  expect(activationTurnAdvanced({ busy: true, turnLive: true, turnStartedAt: 1 }, baseline)).toBe(true)
  expect(activationTurnAdvanced({ busy: true, turnLive: false, turnStartedAt: 2 }, baseline)).toBe(true)
})
