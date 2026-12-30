import {
  type AgentOn,
  type CatalogEntry,
  type CliName,
  cliOf,
  isDefaultGrader,
  newName,
  type Status,
  sameModel,
} from '../shared/api';
import { setUp } from './cli-setup';
import { connectedAny } from './models';

/**
 * A line for a run graded by another model than the published results were, or null. `grader` null is the engine's
 * own choice, which is never the published one: that one needs an API key.
 */
export function graderNote(grader: string | null, published: string | null): string | null {
  if (published === null || sameGrader(grader, published)) return null;
  return `Published results were graded by ${published}, yours by ${grader ?? 'another model'}, so the scores may not compare.`;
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
 * The CLIs a run needs, signed in, as the engine checks it, or null for none. The default grader is whichever can be
 * used; a claude-code or codex grader needs its own; a Claude Code agent needs Claude Code, unless it runs on an API
 * key. An eval that checks the work itself has no grader and the engine refuses a Claude Code agent for it, so it needs
 * Claude Code only to play its customer.
 */
export function cliNeeds(
  entry: Pick<CatalogEntry, 'kind'> &
    Partial<Pick<CatalogEntry, 'couldLookAdversarial' | 'customerHasTools'>>,
  grader: string | null,
  agentType: string | null,
  agentOn: AgentOn | null = null,
  customer: string | null = null,
): CliNeeds | null {
  if (!hasGrader(entry)) {
    const plays = customer !== null && cliOf(customer) === 'claude' && !entry.customerHasTools;
    return plays ? { any: false, clis: ['claude'] } : null;
  }
  const clis: CliName[] = agentType === 'claude-code' && agentOn !== 'api-key' ? ['claude'] : [];
  const name = grader?.trim() ?? '';
  const grading = cliOf(name);
  if (grading !== null && !clis.includes(grading)) clis.push(grading);
  // The engine picks no grader by itself for an eval that could look adversarial.
  const any = name === '' && !entry.couldLookAdversarial;
  return any || clis.length > 0 ? { any, clis } : null;
}

/** Whether Claude Code and Codex, as they are, hold a run back. */
export const clisBlock = (clis: Status['clis'], needs: CliNeeds | null): boolean =>
  needs !== null && !setUp(clis, needs.clis);

/**
 * Whether the run waits for something to be connected: a CLI that it needs in particular, or any model at all while a
 * part of it is `lacking` one. With others connected, which one to use is the person's to choose.
 */
export function connectNeeded(status: Status, needs: CliNeeds | null, lacking: boolean): boolean {
  if (needs && needs.clis.length > 0 && !setUp(status.clis, needs.clis)) return true;
  return lacking && !connectedAny(status);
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
  a === null || b === null ? a === b : sameModel(a, b);
