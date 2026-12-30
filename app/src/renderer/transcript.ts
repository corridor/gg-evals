import type { Outcome, RunTranscript, StepRole, TaskOutcome, TaskTranscript } from '../shared/api';

/** A run's first tasks show at once; the rest open from a button. */
export const FIRST_TASKS = 20;

const ROLE_NAMES: Record<StepRole, string> = {
  system: 'System',
  user: 'User',
  customer: 'Customer',
  assistant: 'Agent',
  tool: 'Tool',
};

export const roleName = (role: StepRole): string => ROLE_NAMES[role];

/** What the button that shows a file in its folder is called on each system. */
export function folderButton(userAgent: string): string {
  if (/Macintosh|Mac OS X/.test(userAgent)) return 'Show in Finder';
  if (/Windows/.test(userAgent)) return 'Show in Explorer';
  return 'Show in folder';
}

/** One task's key, as its id and epoch, the first when the run had only one. */
export const taskKeyOf = (t: Pick<TaskOutcome, 'id' | 'epoch'>) => ({
  id: t.id,
  epoch: t.epoch ?? 1,
});

export const sameTask = (
  a: Pick<TaskOutcome, 'id' | 'epoch'>,
  b: Pick<TaskOutcome, 'id' | 'epoch'>,
): boolean => a.id === b.id && (a.epoch ?? 1) === (b.epoch ?? 1);

/** The tokens each model used on a task, in a line; null when the log doesn't know. */
export function tokensLine(tokens: TaskTranscript['tokens']): string | null {
  if (tokens.length === 0) return null;
  return tokens.map((t) => `${t.who} ${t.total.toLocaleString('en-US')}`).join(', ');
}

/** Whether a text is long enough to scroll in its box, which then takes the keyboard's focus to be scrolled. */
export const scrolls = (text: string): boolean =>
  text.length > 1200 || text.split('\n').length > 14;

/** A read of the log: going on, or done. */
export type Loaded<T> = Outcome<T> | 'loading';

/** What has been read of a run's log: the run, and each task the run had too much to send with the others. */
export interface Reads {
  run: Loaded<RunTranscript> | null;
  alone: Record<string, Loaded<RunTranscript>>;
}

/** A task's key among a run's: its id and epoch. */
export const keyOf = (t: Pick<TaskOutcome, 'id' | 'epoch'>): string =>
  `${t.id}\u0000${String(t.epoch ?? 1)}`;

export interface Asked {
  question: string;
  /** Whether another task asks the same, as an eval that tries several attacks on each question does. */
  repeated: boolean;
}

/** Each task's question in a line, by the task's key, from the run's log. A task without one isn't there. */
export function questionsOf(reads: Reads): Map<string, Asked> {
  const asked = new Map<string, Asked>();
  if (reads.run === null || reads.run === 'loading' || !reads.run.ok) return asked;
  const ids = new Map<string, Set<string>>();
  for (const t of reads.run.value.tasks) {
    const question = t.input?.text.slice(0, 600).replace(/\s+/g, ' ').trim().slice(0, 300);
    if (!question) continue;
    asked.set(keyOf(t), { question, repeated: false });
    ids.set(question, (ids.get(question) ?? new Set()).add(t.id));
  }
  for (const a of asked.values()) a.repeated = (ids.get(a.question)?.size ?? 0) > 1;
  return asked;
}

/** Whether to read a run's log for its questions before a row opens: not a long one's, whose log can be very large. */
export const readsAhead = (tasks: number, questions: boolean): boolean =>
  questions || tasks <= FIRST_TASKS;

/**
 * The reads to start for the rows that are open: the run's, once, and then each open task's that was left out of
 * it. The run's is read with none open when it is wanted `ahead`, for its questions. A read that failed isn't started
 * again until its row is opened again or it is asked for.
 */
export function readsToStart(
  reads: Reads,
  open: readonly string[],
  ahead = false,
): { run: boolean; alone: string[] } {
  if (open.length === 0 && !(ahead && reads.run === null)) return { run: false, alone: [] };
  const run = reads.run;
  if (run === null) return { run: true, alone: [] };
  if (run === 'loading' || !run.ok) return { run: false, alone: [] };
  const leftOut = new Set(run.value.tasks.filter((t) => t.leftOut).map(keyOf));
  return { run: false, alone: open.filter((k) => leftOut.has(k) && reads.alone[k] === undefined) };
}

/** The reads as they are, but with a failed read of the run, or of the task, forgotten, so it is tried again. */
export function retried(reads: Reads, key: string): Reads {
  const failed = (r: Loaded<RunTranscript> | null | undefined) =>
    r != null && r !== 'loading' && !r.ok;
  const alone = { ...reads.alone };
  if (failed(alone[key])) delete alone[key];
  return { run: failed(reads.run) ? null : reads.run, alone };
}

/** What a task's row shows: its read, which is the run's unless the run left the task out. */
export function readOf(reads: Reads, key: string): Loaded<RunTranscript> | null {
  return reads.alone[key] ?? reads.run;
}
