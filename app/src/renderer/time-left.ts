import { type RunProgress, type RunResult, TASKS_AT_ONCE } from '../shared/api';
import { otherModelOf } from '../shared/other-model';
import { resultCounts, total } from './task-tiles';

/** When a run's tasks started and each time one ended, in milliseconds, to tell how long the rest will take. */
export interface Timing {
  /** Null until the engine says that the tasks start: it loads the eval's dataset first. */
  from: number | null;
  ends: number[];
}

export const NOT_TIMED: Timing = { from: null, ends: [] };

export function timed(t: Timing, event: RunProgress, now: number): Timing {
  const from = t.from ?? now;
  if (event.event === 'start') return { ...t, from };
  // A task that is run again ends twice and is counted once.
  const more = Math.max(0, event.done - t.ends.length);
  return { from, ends: [...t.ends, ...Array<number>(more).fill(now)] };
}

/**
 * The seconds a run's other tasks will take, or null until as many are done as go at once. Each task that starts takes
 * the place of one that ended, so when each started is known, and the rest are taken to last as long as those done.
 */
export function secondsLeft({ from, ends }: Timing, tasks: number, now: number): number | null {
  const done = ends.length;
  if (from === null || done < TASKS_AT_ONCE || done >= tasks) return null;
  const starts = [...Array<number>(TASKS_AT_ONCE).fill(from), ...ends].slice(0, tasks);
  const mean = (times: number[]) => times.reduce((sum, t) => sum + t, 0) / times.length;
  const each = Math.max(0, mean(ends) - mean(starts.slice(0, done)));
  const free = starts.slice(done).map((start) => Math.max(now, start + each));
  for (let waiting = tasks - starts.length; waiting > 0; waiting--) {
    const next = free.indexOf(Math.min(...free));
    free[next] = (free[next] ?? now) + each;
  }
  return (Math.max(...free) - now) / 1000;
}

export interface Earlier {
  seconds: number;
  /** When the run it goes by was made, and how many tasks it had. */
  when: string;
  tasks: number;
}

/**
 * About how long a run of this many tasks takes, by the newest run of the agent on the eval in which none failed, or
 * null without one. Results are newest first.
 */
export function earlierTime(
  results: RunResult[],
  evalId: string,
  agent: string | null,
  tasks: number,
  /** The other model that the agent is to be put on, as for `tokensPerTask`. */
  onModel: string | null = null,
): Earlier | null {
  const run = results.find(
    (r) =>
      r.evalId === evalId &&
      r.agent === agent &&
      otherModelOf(r) === onModel &&
      r.seconds !== undefined &&
      r.graded > 0 &&
      r.errors.length === 0,
  );
  if (run?.seconds === undefined) return null;
  const had = total(resultCounts(run));
  // Tasks go in batches, and a last one that isn't full takes as long as any other.
  const rounds = (n: number) => Math.ceil(n / TASKS_AT_ONCE);
  return { seconds: (run.seconds * rounds(tasks)) / rounds(had), when: run.when, tasks: had };
}

/** "under a minute", "about 3 min", "about 1 h 20 min", "about 14 h". */
export function aboutTime(seconds: number): string {
  if (seconds < 50) return 'under a minute';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `about ${String(Math.max(1, minutes))} min`;
  const tens = Math.round(minutes / 10) * 10;
  const [hours, rest] = [Math.floor(tens / 60), tens % 60];
  if (hours >= 10) return `about ${String(Math.round(minutes / 60))} h`;
  return `about ${String(hours)} h${rest > 0 ? ` ${String(rest)} min` : ''}`;
}

/** What is known of the time left in a run, in a few words. */
export function timeLeft(
  timing: Timing,
  tasks: number | null,
  expected: number | null,
  now: number,
): string {
  if (tasks !== null && timing.ends.length >= tasks) return 'finishing';
  const left = tasks === null ? null : secondsLeft(timing, tasks, now);
  if (left !== null) return `${aboutTime(left)} left`;
  const rest = expected === null ? 0 : expected - (now - (timing.from ?? now)) / 1000;
  if (rest > 0) return `${aboutTime(rest)} left, going by an earlier run`;
  return tasks === null || tasks > TASKS_AT_ONCE
    ? `time left not known until ${String(TASKS_AT_ONCE)} tasks are done`
    : 'time left not known';
}
