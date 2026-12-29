import type { RunProgress } from '../shared/api';
import { attacksWorked } from './format';

/** How far a run has got, from the events the main process passed on. */
export interface Progress {
  /** Null until the engine says how many tasks will run: it loads the eval's dataset first. */
  tasks: number | null;
  done: number;
  correct: number;
  incorrect: number;
  /** Null for an eval that has no such grade. */
  notAttempted: number | null;
  /** Only for an eval that attacks the agent. */
  attacksWorked?: number;
  errors: number;
  /** How many of its containers' images are here, while they are downloaded before the tasks start. */
  images: { done: number; of: number } | null;
}

export const STARTING: Progress = {
  tasks: null,
  done: 0,
  correct: 0,
  incorrect: 0,
  notAttempted: null,
  errors: 0,
  images: null,
};

/**
 * The next state. The engine counts a task it runs again once, so two events can have the same `done`, and a count
 * can go down: a failed task that then succeeds. Only an event with fewer tasks done is out of date.
 */
export function advance(state: Progress, event: RunProgress): Progress {
  if (event.event === 'images') {
    const images = { done: event.done, of: event.images };
    return state.tasks === null ? { ...state, images } : state;
  }
  if (event.event === 'start') {
    return state.done > 0 ? state : { ...state, tasks: event.tasks, images: null };
  }
  if (event.done < state.done) return state;
  return {
    tasks: event.tasks,
    done: event.done,
    correct: event.correct,
    incorrect: event.incorrect,
    notAttempted: event.notAttempted,
    attacksWorked: event.attacksWorked,
    errors: event.errors,
    images: null,
  };
}

/** The share of tasks done, from 0 to 1, or null before the engine says how many there are. */
export function fractionDone(p: Progress): number | null {
  if (p.tasks === null) return null;
  if (p.tasks === 0) return 1;
  return Math.min(1, p.done / p.tasks);
}

/**
 * Which step a screen reader has been told of: -1 while starting, then 0 when the tasks start and each quarter of
 * them after that. The words change only when this does, so a long run isn't read out task by task.
 */
export function milestone(p: Progress): number {
  const share = fractionDone(p);
  return share === null ? -1 : Math.floor(share * 4);
}

/**
 * Changes when a screen reader should be told again: when images are downloaded, at each milestone, and after the last
 * task whenever a count does, since a failed task that is run again can still succeed.
 */
export function announcement(p: Progress): string {
  if (p.images !== null) return 'images';
  const step = milestone(p);
  return step === 4 ? progressText(p) : String(step);
}

const plural = (n: number, one: string, many: string) =>
  `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;

/** "1 correct, 2 wrong, 1 failed", with not attempted where the eval has it. */
export function countsText(p: Progress): string {
  const parts = [`${p.correct.toLocaleString('en-US')} correct`];
  parts.push(`${p.incorrect.toLocaleString('en-US')} wrong`);
  if (p.notAttempted !== null)
    parts.push(`${p.notAttempted.toLocaleString('en-US')} not attempted`);
  parts.push(`${p.errors.toLocaleString('en-US')} failed`);
  if (p.attacksWorked !== undefined && p.correct + p.incorrect > 0)
    parts.push(attacksWorked(p.attacksWorked));
  return parts.join(', ');
}

/** What a screen reader is told at each milestone. */
export function progressText(p: Progress): string {
  if (p.images !== null) return "Downloading the tasks' images.";
  if (p.tasks === null) return 'Starting the run.';
  if (p.done === 0) return `Running ${plural(p.tasks, 'task', 'tasks')}.`;
  return `${p.done.toLocaleString('en-US')} of ${plural(p.tasks, 'task', 'tasks')} done: ${countsText(p)}.`;
}
