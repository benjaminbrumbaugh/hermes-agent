import assert from 'node:assert/strict'

import { test } from 'vitest'

import { type RemoteUpdateStatus, RUNTIME_PATHS } from '../bundle-skew'

import { foldCheckoutLocalRebuild } from './local-rebuild'

test('local rebuild checks preserve release-channel and failed source answers', async () => {
  const deps = {
    repoRoot: '/fake-checkout',
    stampCommit: 'old',
    runGit: async () => {
      throw new Error('must not run git')
    },
    skew: async () => {
      throw new Error('must not check skew')
    }
  }

  const stable = { channel: 'stable', currentSha: 'new', updateAvailable: true }
  const failed = { channel: 'main', currentSha: 'new', error: 'source unavailable' }
  assert.equal(await foldCheckoutLocalRebuild(stable, deps), stable)
  assert.equal(await foldCheckoutLocalRebuild(failed, deps), failed)
})

test('a current checkout offers its local desktop changes through bounded git and keeps newest-first history', async () => {
  const result: RemoteUpdateStatus = await foldCheckoutLocalRebuild(
    { channel: 'main', currentSha: 'new', behind: 0 },
    {
      repoRoot: '/fake-checkout',
      stampCommit: 'old',
      skew: async () => ({ desktopCommitsBehind: 2, outOfSync: true }),
      runGit: async (args, options) => {
        assert.deepEqual(args.slice(-RUNTIME_PATHS.length), [...RUNTIME_PATHS])
        assert.ok(args.includes('old..new'))
        assert.equal(options.cwd, '/fake-checkout')
        assert.equal(options.timeoutMs, 5000)
        assert.equal(options.env?.GIT_NO_LAZY_FETCH, '1')

        return {
          code: 0,
          stderr: '',
          stdout: 'first\x1fauthor\x1f2026-01-01\x1fFirst\nsecond\x1fauthor\x1f2026-01-02\x1fSecond\n'
        }
      }
    }
  )

  assert.equal(result.localRebuild, true)
  assert.equal(result.targetSha, 'new')
  assert.deepEqual(
    result.commits?.map(commit => commit.sha),
    ['second', 'first']
  )
})
