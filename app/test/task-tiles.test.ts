import { describe, expect, it } from 'vitest';
import { moreTasks } from '../src/renderer/evals';
import type { Progress } from '../src/renderer/progress';
import {
  countsOf,
  nextTiles,
  resultCounts,
  resultTiles,
  type Tile,
  tileColumns,
  total,
} from '../src/renderer/task-tiles';
import type { RunResult } from '../src/shared/api';

const at = (done: number, counts: Partial<Progress> = {}): Progress => ({
  tasks: 8,
  done,
  correct: 0,
  incorrect: 0,
  notAttempted: null,
  errors: 0,
  ...counts,
});

const play = (...steps: Progress[]): Tile[] =>
  steps.reduce<Tile[]>((tiles, p) => nextTiles(tiles, countsOf(p)), []);

describe('nextTiles', () => {
  it('puts each task that ends after the last tile, in the order they end', () => {
    expect(
      play(
        at(1, { correct: 1 }),
        at(2, { correct: 1, incorrect: 1 }),
        at(3, { correct: 2, incorrect: 1 }),
        at(4, { correct: 2, incorrect: 1, notAttempted: 1 }),
        at(5, { correct: 2, incorrect: 1, notAttempted: 1, errors: 1 }),
      ),
    ).toEqual(['correct', 'wrong', 'correct', 'skipped', 'failed']);
  });

  it('changes a failed tile where it is when its task, run again, gets a grade', () => {
    const failed = [
      at(1, { correct: 1 }),
      at(2, { correct: 1, errors: 1 }),
      at(3, { correct: 2, errors: 1 }),
    ];
    expect(play(...failed)).toEqual(['correct', 'failed', 'correct']);
    expect(play(...failed, at(3, { correct: 3 }))).toEqual(['correct', 'correct', 'correct']);
    expect(play(...failed, at(3, { correct: 2, incorrect: 1 }))).toEqual([
      'correct',
      'wrong',
      'correct',
    ]);
  });

  it('turns the last task correct at the same done, after all of them ended', () => {
    const all = at(8, { correct: 7, errors: 1 });
    expect(play(all).at(-1)).toBe('failed');
    expect(play(all, at(8, { correct: 8 }))).toEqual(Array(8).fill('correct'));
  });

  it('catches up when events were missed, and shows a task with neither grade nor failure', () => {
    const tiles = play(at(1, { errors: 1 }), at(5, { correct: 2, incorrect: 1 }));
    expect(tiles).toHaveLength(5);
    expect([...tiles].sort()).toEqual(['correct', 'correct', 'ungraded', 'ungraded', 'wrong']);
  });

  it('changes nothing when the totals are the same', () => {
    const tiles = play(at(2, { correct: 1, errors: 1 }));
    expect(nextTiles(tiles, countsOf(at(2, { correct: 1, errors: 1 })))).toEqual(tiles);
  });
});

describe('resultCounts', () => {
  it('counts every task of a finished run, the failed ones too', () => {
    const counts = resultCounts({
      scores: [
        { name: 'correct', count: 3 },
        { name: 'incorrect', count: 1 },
        { name: 'not_attempted', count: 2 },
      ],
      errors: ['no answer'],
    } as RunResult);
    expect(counts).toEqual({ correct: 3, wrong: 1, skipped: 2, failed: 1, ungraded: 0 });
    expect(total(counts)).toBe(7);
  });

  it('keeps a task that ended with neither a grade nor a failure', () => {
    const result = {
      scores: [{ name: 'correct', count: 4 }],
      errors: [],
      evalTasks: 1000,
    } as unknown as RunResult;
    const counts = resultCounts(result, 5);
    expect(counts).toEqual({ correct: 4, wrong: 0, skipped: 0, failed: 0, ungraded: 1 });
    expect(moreTasks(total(counts), result.evalTasks)).toBe(20);
    // A result kept before the engine kept its tasks has only its counts to go by.
    expect(total(resultCounts(result))).toBe(4);
  });

  it("counts a saved run's tasks that ended without a grade, from its tasks", () => {
    const result = {
      scores: [{ name: 'correct', count: 1 }],
      errors: ['timeout'],
      tasks: [
        { id: '1', outcome: 'correct', epoch: null },
        { id: '2', outcome: 'error', epoch: null },
        { id: '3', outcome: 'not_graded', epoch: null },
      ],
    } as unknown as RunResult;
    expect(resultCounts(result)).toEqual({
      correct: 1,
      wrong: 0,
      skipped: 0,
      failed: 1,
      ungraded: 1,
    });
    // Watched here as well, it isn't counted twice.
    expect(total(resultCounts(result, 3))).toBe(3);
  });
});

describe('resultTiles', () => {
  const task = (id: string, outcome: string) => ({ id, outcome, epoch: null });

  it('are in the order of the tasks, whichever ended first', () => {
    const result = {
      scores: [{ name: 'correct', count: 1 }],
      errors: ['timeout'],
      tasks: [task('1', 'error'), task('2', 'correct'), task('3', 'not_graded')],
    } as unknown as RunResult;
    expect(resultTiles(result, resultCounts(result))).toEqual(['failed', 'correct', 'ungraded']);
    // Kept before each task's outcome was, it has only its counts.
    const counted = { ...result, tasks: null };
    expect(resultTiles(counted, resultCounts(counted))).toEqual(['correct', 'failed']);
  });
});

describe('tileColumns', () => {
  it('gives one row to a small run and even rows to a larger one', () => {
    expect(tileColumns(5)).toBe(5);
    expect(tileColumns(20)).toBe(20);
    expect(tileColumns(50)).toBe(25);
    expect(tileColumns(100)).toBe(25);
    expect(tileColumns(150)).toBe(30);
  });
});
