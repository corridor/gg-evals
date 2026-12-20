import { describe, expect, it } from 'vitest';
import { STARTING } from '../src/renderer/progress';
import { isShown, recentRuns, type SessionRun } from '../src/renderer/recent';
import type { RunResult } from '../src/shared/api';

const result = (log: string, when: string): RunResult =>
  ({ log, when, evalId: 'simple', agent: 'research' }) as RunResult;

const session = (id: number, startedAt: string, outcome: SessionRun['outcome']): SessionRun => ({
  id,
  evalId: 'simple',
  agent: 'research',
  tasks: 5,
  userModel: null,
  repo: '/repo',
  startedAt: Date.parse(startedAt),
  finishedAt: null,
  outcome,
  progress: STARTING,
  tiles: [],
});

describe('recentRuns', () => {
  const saved = [
    result('/b.eval', '2026-12-20T10:00:00Z'),
    result('/a.eval', '2026-12-18T10:00:00Z'),
  ];

  it('lists a run that finished here once, before and after the saved ones are read again', () => {
    const finished = session(1, '2026-12-20T10:00:00Z', {
      ok: true,
      value: result('/b.eval', '2026-12-20T10:00:00Z'),
    });
    for (const list of [saved, saved.slice(1)]) {
      const recent = recentRuns([finished], list);
      expect(recent.map((r) => r.result?.log)).toEqual(['/b.eval', '/a.eval']);
      expect(recent[0]?.open).toEqual({ id: 1 });
    }
  });

  it('puts the newest first and says how each ended', () => {
    const runs = [
      session(4, '2026-12-21T10:00:00Z', null),
      session(3, '2026-12-19T10:00:00Z', { ok: false, reason: 'cancelled', error: 'Stopped.' }),
      session(2, '2026-12-19T09:00:00Z', { ok: false, reason: 'engine', error: 'x' }),
    ];
    expect(recentRuns(runs, saved).map((r) => r.state)).toEqual([
      'running',
      'done',
      'stopped',
      'failed',
      'done',
    ]);
  });

  it('knows which one is shown', () => {
    const [running, newest] = recentRuns([session(4, '2026-12-21T10:00:00Z', null)], saved);
    if (!running || !newest) throw new Error('two runs expected');
    expect(isShown(running, { id: 4 })).toBe(true);
    expect(isShown(newest, { log: '/b.eval' })).toBe(true);
    expect(isShown(newest, { id: 4 })).toBe(false);
    expect(isShown(running, null)).toBe(false);
  });
});
