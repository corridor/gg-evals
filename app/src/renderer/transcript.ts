import type { StepRole, TaskOutcome, TaskTranscript } from '../shared/api';

/** A run's first tasks show at once; the rest open from a button. */
export const FIRST_TASKS = 20;

const ROLE_NAMES: Record<StepRole, string> = {
  system: 'System',
  user: 'User',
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
