import { describe, expect, it } from 'vitest';
import {
  aboutTime,
  earlierTime,
  NOT_TIMED,
  secondsLeft,
  type Timing,
  timed,
  timeLeft,
} from '../src/renderer/time-left';
import type { RunProgress, RunResult } from '../src/shared/api';

const S = 1000;
/** Tasks that ended at these seconds, in a run whose tasks started at 0. */
const ended = (...ends: number[]): Timing => ({ from: 0, ends: ends.map((s) => s * S) });

describe('the time left in a run', () => {
  it('is not known until as many tasks are done as run at once', () => {
    expect(secondsLeft(ended(10, 10, 10), 100, 10 * S)).toBeNull();
    expect(timeLeft(ended(10, 10, 10), 100, null, 10 * S)).toBe(
      'time left not known until 4 tasks are done',
    );
    // With no more than that, it never is.
    expect(timeLeft(ended(10), 3, null, 10 * S)).toBe('time left not known');
  });

  it('minds that four tasks run at a time', () => {
    // 10 seconds each: 96 more are 24 rounds of four, not 96 times 10 seconds.
    expect(secondsLeft(ended(10, 10, 10, 10), 100, 10 * S)).toBeCloseTo(240);
    // Eight done after two rounds, and one left, which has just started.
    expect(secondsLeft(ended(10, 10, 10, 10, 20, 20, 20, 20), 9, 20 * S)).toBeCloseTo(10);
  });

  it('never goes below none when the last tasks take longer', () => {
    expect(secondsLeft(ended(10, 10, 10, 10), 5, 60 * S)).toBe(0);
    expect(timeLeft(ended(1, 1, 1), 3, null, S)).toBe('finishing');
  });

  it('goes by an earlier run before then, and says so', () => {
    const waiting = { from: 0, ends: [] };
    expect(timeLeft(NOT_TIMED, null, 300, 0)).toBe('about 5 min left, going by an earlier run');
    expect(timeLeft(waiting, 20, 300, 120 * S)).toBe('about 3 min left, going by an earlier run');
    // It took longer than that one, so that one says no more.
    expect(timeLeft(waiting, 20, 300, 301 * S)).toContain('not known');
  });
});

it('keeps when each task ended, and one that runs again once', () => {
  const task = (done: number): RunProgress => ({
    event: 'task',
    done,
    tasks: 5,
    correct: done,
    incorrect: 0,
    notAttempted: null,
    errors: 0,
  });
  let t = timed(NOT_TIMED, { event: 'start', tasks: 5 }, 100);
  t = timed(t, task(1), 200);
  t = timed(t, task(1), 300);
  expect(timed(t, task(2), 400)).toEqual({ from: 100, ends: [200, 400] });
});

describe('the time a run may take, before Start', () => {
  const run = (over: Partial<RunResult>): RunResult =>
    ({
      evalId: 'simple',
      agent: 'bot',
      when: '2026-12-20T10:00:00Z',
      scores: [{ name: 'correct', count: 5 }],
      graded: 5,
      errors: [],
      tasks: null,
      seconds: 80,
      ...over,
    }) as RunResult;

  it('goes by the newest run of the same agent on the same eval in which none failed', () => {
    const results = [
      run({ agent: 'other', seconds: 1 }),
      run({ evalId: 'hard', seconds: 1 }),
      run({ errors: ['timeout'], seconds: 1 }),
      run({ seconds: undefined }),
      run({}),
      run({ seconds: 1 }),
    ];
    // 5 tasks are two rounds of four, and 21 are six.
    expect(earlierTime(results, 'simple', 'bot', 21)).toEqual({
      seconds: 240,
      when: '2026-12-20T10:00:00Z',
      tasks: 5,
    });
  });

  it('counts whole batches of the four that go at once', () => {
    const took = (had: number, seconds: number, tasks: number) =>
      earlierTime(
        [run({ graded: had, scores: [{ name: 'correct', count: had }], seconds })],
        'simple',
        'bot',
        tasks,
      )?.seconds;
    // Two minutes for each batch.
    expect([1, 4, 5, 8, 9, 20].map((tasks) => took(4, 120, tasks))).toEqual([
      120, 120, 240, 240, 360, 600,
    ]);
    expect([took(5, 240, 20), took(8, 240, 20), took(9, 360, 4)]).toEqual([600, 600, 120]);
  });

  it('is not known without one', () => {
    expect(earlierTime([run({ agent: 'other' })], 'simple', 'bot', 5)).toBeNull();
    expect(earlierTime([run({ seconds: undefined })], 'simple', 'bot', 5)).toBeNull();
  });
});

it('says a time roughly, as it is one', () => {
  expect([0, 49, 50, 170, 3540, 3600, 4700, 50_000].map(aboutTime)).toEqual([
    'under a minute',
    'under a minute',
    'about 1 min',
    'about 3 min',
    'about 59 min',
    'about 1 h',
    'about 1 h 20 min',
    'about 14 h',
  ]);
});
