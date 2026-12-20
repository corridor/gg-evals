import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  change,
  likelyText,
  percent,
  rangeLabel,
  scoreText,
  share,
  shortScore,
} from '../src/renderer/format';
import type { RunResult } from '../src/shared/api';

// Made by test/make-percent-fixture.py: Python's `:.0%` where it differs from Math.round, and a hash of all of it.
interface Fixture {
  max_n: number;
  sha256: string;
  shares: [number, number, string][];
  likely: [number, number, number, number, string, string][];
}
const fixture = JSON.parse(
  fs.readFileSync(path.join(import.meta.dirname, 'percent-fixture.json'), 'utf8'),
) as Fixture;

// The engine's Wilson interval, step for step, so the ends come out the same to the last bit.
function wilson(k: number, n: number): [number, number] {
  const z = 1.96;
  const s = k / n;
  const middle = s + (z * z) / (2 * n);
  const spread = z * Math.sqrt((s * (1 - s)) / n + (z * z) / (4 * n * n));
  const low = (middle - spread) / (1 + (z * z) / n);
  const high = (middle + spread) / (1 + (z * z) / n);
  return [k === 0 ? 0 : Math.max(0, low), k === n ? 1 : Math.min(1, high)];
}

function run(correct: number, graded: number, when = '2026-12-16T09:00:00+00:00'): RunResult {
  return {
    evalId: 'simpleqa_verified',
    agent: 'research',
    when,
    scores: [
      { name: 'correct', count: correct },
      { name: 'incorrect', count: graded - correct },
    ],
    graded,
    likely: graded ? [0.2, 0.8] : null,
    errors: [],
    grader: 'g',
    publishedGrader: null,
    userModel: null,
    publishedUserModel: null,
    note: null,
    agentTokens: null,
    graderTokens: 0,
    userTokens: null,
    fullRunTokens: null,
    evalTasks: 1000,
    log: '/l',
  };
}

describe('format', () => {
  it('writes scores and the likely range', () => {
    expect(scoreText(run(3, 5))).toBe('3 of 5 correct');
    expect(shortScore(run(3, 5))).toBe('3 of 5');
    expect(likelyText([0.2307, 0.8824])).toBe('likely 23% to 88%');
    expect(share(run(0, 0))).toBeNull();
  });

  it('says how a run changed from the one before', () => {
    expect(change(run(3, 5), run(2, 5))).toMatch(/^up 20 points from 40% on /);
    expect(change(run(2, 5), run(3, 5))).toMatch(/^down 20 points from 60% on /);
    expect(change(run(6, 10), run(3, 5))).toMatch(/^the same as 60% on /);
    expect(change(run(3, 5), run(0, 0))).toBeNull();
  });

  it('puts a range bar into words, with the run before when it is drawn', () => {
    expect(rangeLabel(run(3, 5))).toBe('3 of 5 correct, likely 20% to 80%');
    expect(rangeLabel(run(3, 5), run(0, 0))).toBe(
      '3 of 5 correct, likely 20% to 80%; the run before, 0 of 0 correct',
    );
  });

  it('counts the change from the percents shown, so it adds up', () => {
    expect(change(run(2, 3), run(1, 3))).toMatch(/^up 34 points from 33% on /);
    expect(change(run(1, 6), run(1, 3))).toMatch(/^down 16 points from 33% on /);
  });
});

describe('percent', () => {
  it('rounds half to even, as Python does', () => {
    expect(percent(0.625)).toBe('62%');
    expect(percent(0.635)).toBe('64%');
    expect(percent(0.005)).toBe('0%');
    expect(percent(1)).toBe('100%');
  });

  it("agrees with Python where Math.round doesn't", () => {
    expect(fixture.shares.length).toBeGreaterThan(0);
    for (const [k, n, shown] of fixture.shares)
      expect([k, n, percent(k / n)]).toEqual([k, n, shown]);
    for (const [k, n, low, high, shownLow, shownHigh] of fixture.likely) {
      expect([k, n, percent(low), percent(high)]).toEqual([k, n, shownLow, shownHigh]);
    }
  });

  it('agrees with Python for every k of n up to 2000, and their likely ends', () => {
    const lines: string[] = [];
    for (let n = 1; n <= fixture.max_n; n++) {
      for (let k = 0; k <= n; k++) {
        const [low, high] = wilson(k, n);
        lines.push(`${percent(k / n)} ${percent(low)} ${percent(high)}`);
      }
    }
    expect(createHash('sha256').update(lines.join('\n')).digest('hex')).toBe(fixture.sha256);
  });
});
