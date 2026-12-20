import { describe, expect, it } from 'vitest';
import type { RunResult } from '../src/shared/api';
import { change, likelyText, scoreText, share, shortScore } from '../src/renderer/format';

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
    note: null,
    agentTokens: null,
    graderTokens: 0,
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
});
