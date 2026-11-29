import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { createClientSessionState } from '@/lib/chat-runtime'
import type { SessionInfo } from '@/types/hermes'

import { $liveWorkRoster, setLiveWorkRosterSource } from './live-work-roster'
import {
  $cronSessions,
  $messagingSessions,
  $sessions,
  $unreadFinishedSessionIds,
  markAllSessionsRead,
  setCronSessions,
  setMessagingSessions,
  setSessions
} from './session'
import {
  $delegatedProgressBySessionId,
  $delegatingSessionIds,
  $sessionDotStateById,
  $unreadSessionCount,
  hasLiveTurn,
  showsRunningArc,
  unreadSessionCount
} from './session-dot-state'
import { clearAllSessionStates, publishSessionState } from './session-states'
import { $unreadWriteGuard } from './session-unread-remote'
import { $subagentsBySession, type SubagentProgress } from './subagents'

describe('showsRunningArc', () => {
  it('keeps the arc when an authoritative turn goes quiet', () => {
    expect(showsRunningArc('working')).toBe(true)
    expect(showsRunningArc('stalled')).toBe(true)
  })

  it('yields to the needs-input treatment rather than running both', () => {
    expect(showsRunningArc('needs-input')).toBe(false)
  })

  it('keeps the arc while subagents or background processes outlive the turn', () => {
    expect(showsRunningArc('background')).toBe(true)
  })

  it('leaves a session that is not running unmarked', () => {
    expect(showsRunningArc('idle')).toBe(false)
    expect(showsRunningArc('unread')).toBe(false)
  })
})

describe('hasLiveTurn', () => {
  it('counts a turn waiting on an answer as still live', () => {
    expect(hasLiveTurn('needs-input')).toBe(true)
  })

  it('covers everything the arc covers', () => {
    for (const state of ['background', 'idle', 'needs-input', 'stalled', 'unread', 'working'] as const) {
      expect(hasLiveTurn(state) || !showsRunningArc(state)).toBe(true)
    }
  })

  it('excludes a finished session', () => {
    expect(hasLiveTurn('unread')).toBe(false)
  })
})

describe('$delegatingSessionIds', () => {
  const subagent = (status: SubagentProgress['status'], extra: Partial<SubagentProgress> = {}): SubagentProgress => ({
    id: 'sub-1',
    parentId: null,
    goal: 'do a thing',
    status,
    taskCount: 1,
    taskIndex: 0,
    startedAt: 0,
    updatedAt: 0,
    filesRead: [],
    filesWritten: [],
    stream: [],
    ...extra
  })

  afterEach(() => {
    clearAllSessionStates()
    $subagentsBySession.set({})
    $sessions.set([])
    $liveWorkRoster.set({})
  })

  it('claims the stored id while a subagent is running after the parent turn ended', () => {
    publishSessionState('runtime-1', { ...createClientSessionState('stored-1'), busy: false })
    $subagentsBySession.set({ 'runtime-1': [subagent('running')] })

    expect($delegatingSessionIds.get()).toContain('stored-1')
  })

  it('drops the session once every subagent reaches a terminal status', () => {
    publishSessionState('runtime-1', { ...createClientSessionState('stored-1'), busy: false })
    $subagentsBySession.set({ 'runtime-1': [subagent('running')] })
    $subagentsBySession.set({ 'runtime-1': [subagent('completed')] })

    expect($delegatingSessionIds.get()).not.toContain('stored-1')
  })

  it('falls back to the runtime id for a not-yet-persisted conversation', () => {
    $subagentsBySession.set({ 'runtime-fresh': [subagent('queued')] })

    expect($delegatingSessionIds.get()).toContain('runtime-fresh')
  })

  it('merges runtime aliases and deduplicates the same child during lineage rotation', () => {
    $sessions.set([storedRow('tip', { _lineage_ids: ['root', 'mid', 'tip'], _lineage_root_id: 'root' })])
    publishSessionState('runtime-old', { ...createClientSessionState('mid'), busy: false })
    publishSessionState('runtime-new', { ...createClientSessionState('tip'), busy: false })
    $subagentsBySession.set({
      'runtime-old': [
        subagent('running', {
          apiCallCount: 2,
          hasReportedStart: true,
          lastTool: 'read_file',
          maxIterations: 10,
          startedAt: 1_000,
          updatedAt: 3_000
        })
      ],
      'runtime-new': [
        subagent('running', {
          apiCallCount: 3,
          hasReportedStart: true,
          lastTool: 'browser_click',
          maxIterations: 10,
          startedAt: 1_000,
          updatedAt: 3_000
        }),
        subagent('running', {
          apiCallCount: 4,
          hasReportedStart: true,
          id: 'sub-2',
          maxIterations: 20,
          startedAt: 1_500,
          updatedAt: 2_500
        })
      ]
    })

    expect($delegatedProgressBySessionId.get().root).toEqual({
      activeCount: 2,
      apiCallCount: 7,
      lastTool: 'browser_click',
      maxIterations: 30,
      startedAt: 1_000
    })

    const aliases = $subagentsBySession.get()
    $subagentsBySession.set({
      'runtime-new': aliases['runtime-new'],
      'runtime-old': aliases['runtime-old']
    })
    expect($delegatedProgressBySessionId.get().root).toEqual({
      activeCount: 2,
      apiCallCount: 7,
      lastTool: 'browser_click',
      maxIterations: 30,
      startedAt: 1_000
    })

    $subagentsBySession.set({
      'runtime-old': [
        subagent('running', {
          apiCallCount: 3,
          hasReportedStart: true,
          lastTool: 'browser_click',
          maxIterations: 10,
          startedAt: 1_000,
          updatedAt: 3_000
        })
      ],
      'runtime-new': [
        subagent('running', {
          apiCallCount: 3,
          hasReportedStart: true,
          lastTool: 'browser_click',
          maxIterations: 10,
          startedAt: 2_000,
          updatedAt: 3_000
        })
      ]
    })
    expect($delegatedProgressBySessionId.get().root?.startedAt).toBe(1_000)

    $subagentsBySession.set({
      'runtime-old': [subagent('completed', { updatedAt: 1_000 })],
      'runtime-new': [subagent('running', { updatedAt: 9_000 })]
    })
    expect($delegatedProgressBySessionId.get().root).toBeUndefined()
    expect($delegatingSessionIds.get()).not.toContain('root')
  })

  it('clears stale detailed progress when a newer authoritative roster confirms idle', () => {
    publishSessionState('runtime-1', { ...createClientSessionState('stored-1'), busy: false })
    $subagentsBySession.set({ 'runtime-1': [subagent('running', { updatedAt: 100 })] })
    expect($delegatedProgressBySessionId.get()['stored-1']?.activeCount).toBe(1)

    setLiveWorkRosterSource('backend', [], 200, ['stored-1'])

    expect($delegatingSessionIds.get()).not.toContain('stored-1')
    expect($delegatedProgressBySessionId.get()['stored-1']).toBeUndefined()

    $subagentsBySession.set({ 'runtime-1': [subagent('running', { updatedAt: 300 })] })
    expect($delegatingSessionIds.get()).toContain('stored-1')
    expect($delegatedProgressBySessionId.get()['stored-1']?.activeCount).toBe(1)
  })
})

const storedRow = (id: string, extra: Partial<SessionInfo> = {}): SessionInfo =>
  ({ id, message_count: 1, source: 'cli', started_at: 0, title: id, ...extra }) as SessionInfo

describe('persisted unread (backend watermark)', () => {
  beforeEach(() => {
    clearAllSessionStates()
    $sessions.set([])
    $unreadFinishedSessionIds.set([])
    $unreadWriteGuard.set(new Map())
  })

  afterEach(() => {
    clearAllSessionStates()
    $sessions.set([])
    $unreadFinishedSessionIds.set([])
    $unreadWriteGuard.set(new Map())
  })

  it('claims unread for a session whose row carries unread: true', () => {
    setSessions([storedRow('s1', { unread: true })])

    expect($sessionDotStateById.get()['s1']).toBe('unread')
  })

  it('keeps draft weaker than persisted unread', () => {
    // A blank tile (no busy, no messages, message_count 0) is a draft; the
    // persisted unread claim must speak over it.
    setSessions([storedRow('s1', { message_count: 0, unread: true })])
    publishSessionState('rt1', createClientSessionState('s1'))

    expect($sessionDotStateById.get()['s1']).toBe('unread')
  })

  it('lets working outrank persisted unread', () => {
    setSessions([storedRow('s1', { unread: true })])
    publishSessionState('rt1', { ...createClientSessionState('s1'), busy: true })

    expect($sessionDotStateById.get()['s1']).toBe('working')
  })

  it('fences a stale page with the write guard', () => {
    const guard = new Map<string, { at: number; value: boolean }>()
    guard.set('s1', { at: Date.now(), value: true })
    $unreadWriteGuard.set(guard)

    // A page issued before our PATCH still says read — keep OUR value.
    setSessions([storedRow('s1', { unread: false })])
    expect($sessionDotStateById.get()['s1']).toBe('unread')

    // The guard expires: the page wins and the dot drops.
    const expired = new Map<string, { at: number; value: boolean }>()
    expired.set('s1', { at: Date.now() - 60_000, value: true })
    $unreadWriteGuard.set(expired)
    expect($sessionDotStateById.get()['s1']).not.toBe('unread')
  })

  it('leaves a row alone when the backend omits the flag (older runtime)', () => {
    setSessions([storedRow('s1')])

    expect($sessionDotStateById.get()['s1'] ?? 'idle').not.toBe('unread')
  })
})

describe('unreadSessionCount', () => {
  it('counts listed unread rows and skips archived', () => {
    expect(
      unreadSessionCount({ a: 'unread', b: 'working', c: 'unread' }, [
        { id: 'a' },
        { id: 'b' },
        { archived: true, id: 'c' },
        { id: 'missing' }
      ])
    ).toBe(1)
  })

  it('does not count alias keys that are not listed rows', () => {
    expect(unreadSessionCount({ tip: 'unread', root: 'unread' }, [{ id: 'tip' }])).toBe(1)
  })
})

describe('$unreadSessionCount (titlebar badge)', () => {
  beforeEach(() => {
    clearAllSessionStates()
    $sessions.set([])
    $cronSessions.set([])
    $messagingSessions.set([])
    $unreadFinishedSessionIds.set([])
    $unreadWriteGuard.set(new Map())
  })

  afterEach(() => {
    clearAllSessionStates()
    $sessions.set([])
    $cronSessions.set([])
    $messagingSessions.set([])
    $unreadFinishedSessionIds.set([])
    $unreadWriteGuard.set(new Map())
  })

  it('does not count an unread cron session — cron runs finish unwatched by design (#93552)', () => {
    setCronSessions([storedRow('cron-1', { source: 'cron' })])
    $unreadFinishedSessionIds.set(['cron-1'])

    // The cron row itself still paints unread in the sidebar cron section...
    expect($sessionDotStateById.get()['cron-1']).toBe('unread')
    // ...but the titlebar badge stays quiet.
    expect($unreadSessionCount.get()).toBe(0)
  })

  it('counts an unread regular session', () => {
    setSessions([storedRow('reg-1', { unread: true })])

    expect($unreadSessionCount.get()).toBe(1)
  })

  it('counts regular + messaging but never cron', () => {
    setSessions([storedRow('reg-1', { unread: true })])
    setMessagingSessions([storedRow('msg-1')])
    setCronSessions([storedRow('cron-1', { source: 'cron' })])
    $unreadFinishedSessionIds.set(['msg-1', 'cron-1'])

    expect($unreadSessionCount.get()).toBe(2)
  })

  it('mark-all-read clears regular and cron unread alike', () => {
    setSessions([storedRow('reg-1')])
    setCronSessions([storedRow('cron-1', { source: 'cron' })])
    $unreadFinishedSessionIds.set(['reg-1', 'cron-1'])

    expect($unreadSessionCount.get()).toBe(1)
    expect($sessionDotStateById.get()['cron-1']).toBe('unread')

    markAllSessionsRead()

    expect($unreadSessionCount.get()).toBe(0)
    expect($sessionDotStateById.get()['cron-1']).not.toBe('unread')
  })
})
