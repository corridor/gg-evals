import { describe, expect, it } from 'vitest';
import {
  advance,
  announcement,
  countsText,
  fractionDone,
  milestone,
  type Progress,
  progressText,
  STARTING,
} from '../src/renderer/progress';
import type { RunProgress } from '../src/shared/api';

const task = (
  done: number,
  tasks = 8,
  more: Partial<Extract<RunProgress, { event: 'task' }>> = {},
): RunProgress => ({
  event: 'task',
  done,
  tasks,
  correct: done,
  incorrect: 0,
  notAttempted: null,
  errors: 0,
  ...more,
});

const played = (...events: RunProgress[]): Progress => events.reduce(advance, STARTING);

describe('advance', () => {
  it('starts with no tasks known, then takes the count from start', () => {
    expect(STARTING.tasks).toBeNull();
    expect(played({ event: 'start', tasks: 8 })).toMatchObject({ tasks: 8, done: 0 });
  });

  it('takes the counts of each task event', () => {
    expect(
      played(
        { event: 'start', tasks: 8 },
        task(1),
        task(2, 8, { correct: 1, incorrect: 1, notAttempted: 0 }),
      ),
    ).toMatchObject({ tasks: 8, done: 2, correct: 1, incorrect: 1, notAttempted: 0, errors: 0 });
  });

  it('takes a task that failed and then succeeded, which leaves the done as it was', () => {
    const p = played(task(3, 8, { correct: 2, errors: 1 }), task(3));
    expect(p).toMatchObject({ done: 3, correct: 3, errors: 0 });
  });

  it('drops a task event with fewer tasks done than it has', () => {
    expect(played(task(3), task(2, 8, { correct: 0 }))).toMatchObject({ done: 3, correct: 3 });
  });

  it('ignores a late start once tasks have ended', () => {
    expect(played(task(2), { event: 'start', tasks: 99 }).tasks).toBe(8);
  });

  it('runs from a task event alone, if start never came', () => {
    expect(played(task(1, 5)).tasks).toBe(5);
  });
});

describe('fractionDone and milestone', () => {
  it('has no share before the tasks are known', () => {
    expect(fractionDone(STARTING)).toBeNull();
    expect(milestone(STARTING)).toBe(-1);
  });

  it('treats a run of no tasks as done', () => {
    expect(fractionDone(played({ event: 'start', tasks: 0 }))).toBe(1);
  });

  it('moves a step only at each quarter, so a screen reader is not told every task', () => {
    const steps = Array.from({ length: 101 }, (_, i) =>
      milestone(i === 0 ? played({ event: 'start', tasks: 100 }) : played(task(i, 100))),
    );
    const changes = steps.filter((s, i) => i > 0 && s !== steps[i - 1]).length;
    expect(changes).toBe(4);
    expect(steps[0]).toBe(0);
    expect(steps[100]).toBe(4);
  });
});

describe('text', () => {
  it('says the counts, with not attempted only where the eval has it', () => {
    expect(countsText(played(task(3, 5, { correct: 1, incorrect: 1, errors: 1 })))).toBe(
      '1 correct, 1 wrong, 1 failed',
    );
    expect(countsText(played(task(2, 5, { correct: 1, incorrect: 0, notAttempted: 1 })))).toBe(
      '1 correct, 0 wrong, 1 not attempted, 0 failed',
    );
  });

  it('says what a screen reader hears at each step', () => {
    expect(progressText(STARTING)).toBe('Starting the run.');
    const images = played({ event: 'images', done: 2, images: 9 });
    expect([images.tasks, images.images]).toEqual([null, { done: 2, of: 9 }]);
    expect(progressText(images)).toBe("Downloading the tasks' images.");
    // Said once, and not for each image.
    expect(announcement(images)).not.toBe(announcement(STARTING));
    expect(announcement(advance(images, { event: 'images', done: 3, images: 9 }))).toBe(
      announcement(images),
    );
    const started = advance(images, { event: 'start', tasks: 8 });
    expect([started.tasks, started.images]).toEqual([8, null]);
    expect(progressText(played({ event: 'start', tasks: 1 }))).toBe('Running 1 task.');
    expect(progressText(played(task(1200, 1266)))).toBe(
      '1,200 of 1,266 tasks done: 1,200 correct, 0 wrong, 0 failed.',
    );
  });
});

describe('announcement', () => {
  it('stays the same between milestones', () => {
    expect(announcement(played(task(3)))).toBe(announcement(played(task(2))));
  });

  it('changes when the last task, run again, ends another way', () => {
    const failed = played(task(8, 8, { correct: 7, errors: 1 }));
    expect(announcement(advance(failed, task(8)))).not.toBe(announcement(failed));
  });
});
