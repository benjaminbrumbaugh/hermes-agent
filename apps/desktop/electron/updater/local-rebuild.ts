import { foldLocalRebuildIntoStatus, type RemoteUpdateStatus, type RunGit, RUNTIME_PATHS } from '../bundle-skew'
import type { BundleSkewResult } from '../bundle-skew'

interface CheckoutStatus extends RemoteUpdateStatus {
  channel?: string
  currentSha?: string
}

interface LocalRebuildCheck {
  stampCommit?: string
  repoRoot: string
  runGit: RunGit
  skew: () => Promise<BundleSkewResult>
}

/** Source probes own remote/channel status; only the running bundle knows its build age. */
export async function foldCheckoutLocalRebuild<S extends CheckoutStatus>(
  status: S,
  deps: LocalRebuildCheck
): Promise<S> {
  const currentSha = status.currentSha

  // A release apply can move the checkout, so it must never become a local rebuild.
  if (!currentSha || (status.channel && status.channel !== 'main')) {
    return status
  }

  return foldLocalRebuildIntoStatus(status, {
    currentSha,
    listCommits: () =>
      deps.stampCommit ? listRuntimeCommits(deps.stampCommit, currentSha, deps) : Promise.resolve([]),
    skew: deps.skew
  })
}

async function listRuntimeCommits(fromSha: string, toSha: string, { repoRoot, runGit }: LocalRebuildCheck) {
  const log = await runGit(
    [
      'log',
      '--reverse',
      '--date=iso-strict',
      '--pretty=%H%x1f%an%x1f%ad%x1f%s',
      `${fromSha}..${toSha}`,
      '--',
      ...RUNTIME_PATHS
    ],
    {
      cwd: repoRoot,
      env: { ...process.env, GIT_NO_LAZY_FETCH: '1', GIT_TERMINAL_PROMPT: '0', GCM_INTERACTIVE: 'Never' },
      timeoutMs: 5000
    }
  )

  if (log.code !== 0) {
    return []
  }

  return log.stdout
    .split('\n')
    .map(line => line.split('\x1f'))
    .filter(parts => parts.length === 4 && parts[0])
    .map(([sha, author, date, summary]) => ({
      sha,
      author,
      summary,
      at: Number.isFinite(Date.parse(date)) ? Date.parse(date) : 0
    }))
    .reverse()
}
