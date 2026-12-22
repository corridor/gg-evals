import {
  type CatalogEntry,
  type CliName,
  cliOf,
  isDefaultGrader,
  newName,
  type Status,
} from '../shared/api';
import { cliNames, setUp, usableClis } from './cli-setup';

/**
 * What the grader pill says: the person's own Claude Code or Codex when none is named, as the engine picks Claude Code
 * first, "published" for the grader of the published results, or else the model's own name.
 */
export function graderLabel(
  grader: string,
  published: string | null,
  status: Status | null,
): string {
  const name = grader.trim();
  if (name === '') {
    const first = status ? usableClis(status.clis).slice(0, 1) : [];
    return `Grader: ${first.length > 0 ? cliNames(first) : 'Claude Code or Codex'}`;
  }
  if (name === published) return 'Grader: published';
  return `Grader: ${name.split('/').pop() || name}`;
}

/**
 * A line for a run graded by another model than the published results were, or null. `grader` null is the engine's
 * own choice, which is never the published one: that one needs an API key.
 */
export function graderNote(grader: string | null, published: string | null): string | null {
  if (published === null || grader === published) return null;
  return "The grader isn't the one the published results used, so the score may not compare with theirs.";
}

/**
 * Whether the eval has a grader. One that hands the agent its own tools (its kind is "tools") checks the work itself,
 * as the engine has it, and refuses a grader.
 */
export const hasGrader = (entry: Pick<CatalogEntry, 'kind'>): boolean => entry.kind !== 'tools';

/** The CLIs a run needs: Claude Code or Codex, whichever can be used, and these in particular. */
export interface CliNeeds {
  any: boolean;
  clis: CliName[];
}

/**
 * The CLIs a run needs, as the engine checks it, or null for none. The default grader is whichever can be used; a
 * claude-code or codex grader needs its own; a Claude Code agent needs Claude Code. An eval that checks the work itself
 * needs neither, and the engine refuses Claude Code for it.
 */
export function cliNeeds(
  entry: Pick<CatalogEntry, 'kind'>,
  grader: string | null,
  agentType: string | null,
): CliNeeds | null {
  if (!hasGrader(entry)) return null;
  const clis: CliName[] = agentType === 'claude-code' ? ['claude'] : [];
  const name = grader?.trim() ?? '';
  const grading = cliOf(name);
  if (grading !== null && !clis.includes(grading)) clis.push(grading);
  const any = name === '';
  return any || clis.length > 0 ? { any, clis } : null;
}

/** Whether Claude Code and Codex, as they are, hold a run back. */
export const clisBlock = (clis: Status['clis'], needs: CliNeeds | null): boolean =>
  needs !== null && !setUp(clis, needs.clis);

/**
 * Whether the Run card shows the guide to setting up Claude Code or Codex: while the run needs one that isn't ready or
 * the person asked for it, and, once it is ready, until it is put away.
 */
export function guideShown(o: {
  ready: boolean;
  needed: boolean;
  asked: boolean;
  guided: boolean;
}): boolean {
  return o.ready ? o.guided : o.needed || o.asked;
}

/**
 * The grader to run a saved run again with, by the name it has now. A result names the model that graded, not whether
 * it was chosen: one that the engine picks by itself is taken as its choice, which is what they get without choosing.
 */
export function againGrader(grader: string | null): string | null {
  const now = grader === null ? null : newName(grader);
  return now !== null && isDefaultGrader(now) ? null : now;
}

/** Whether two runs had the same grader, by whichever name each has it. */
export const sameGrader = (a: string | null, b: string | null): boolean =>
  (a === null ? null : newName(a)) === (b === null ? null : newName(b));
