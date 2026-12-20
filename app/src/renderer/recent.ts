import type { Outcome, RunResult, TaskCount } from '../shared/api';
import type { Progress } from './progress';
import type { Tile } from './task-tiles';

export interface SessionRun {
  id: number;
  evalId: string;
  agent: string;
  tasks: TaskCount;
  userModel: string | null;
  repo: string;
  startedAt: number;
  finishedAt: number | null;
  outcome: Outcome<RunResult> | null;
  /** How far it has got, while it runs. Each run starts from nothing. */
  progress: Progress;
  tiles: Tile[];
}

/** A run to show: one of this session by its id, or a saved one by its log. */
export type ShownRun = { id: number } | { log: string };

export interface RecentRun {
  key: string;
  open: ShownRun;
  evalId: string;
  agent: string;
  when: number;
  state: 'running' | 'done' | 'stopped' | 'failed';
  result: RunResult | null;
  run: SessionRun | null;
}

const logOf = (run: SessionRun): string | null => (run.outcome?.ok ? run.outcome.value.log : null);

function stateOf(run: SessionRun): RecentRun['state'] {
  if (run.outcome === null) return 'running';
  if (run.outcome.ok) return 'done';
  return run.outcome.reason === 'cancelled' ? 'stopped' : 'failed';
}

/**
 * This session's runs and the repository's saved ones, newest first and each once: a run that finished here is also
 * in the saved ones as soon as they are read again.
 */
export function recentRuns(runs: SessionRun[], saved: RunResult[]): RecentRun[] {
  const here = new Set(runs.map(logOf));
  return [
    ...runs.map(
      (run): RecentRun => ({
        key: `run-${String(run.id)}`,
        open: { id: run.id },
        evalId: run.evalId,
        agent: run.agent,
        when: run.startedAt,
        state: stateOf(run),
        result: run.outcome?.ok ? run.outcome.value : null,
        run,
      }),
    ),
    ...saved
      .filter((r) => !here.has(r.log))
      .map(
        (r): RecentRun => ({
          key: r.log,
          open: { log: r.log },
          evalId: r.evalId,
          agent: r.agent,
          when: Date.parse(r.when) || 0,
          state: 'done',
          result: r,
          run: null,
        }),
      ),
  ].sort((a, b) => b.when - a.when);
}

export const isShown = (recent: RecentRun, shown: ShownRun | null): boolean => {
  if (shown === null) return false;
  if ('id' in shown) return recent.run?.id === shown.id;
  return recent.result?.log === shown.log;
};
