import { type CatalogEntry, cliOf, RUN_ON, type RunOn, type Status } from '../shared/api';
import { hasGrader, sameGrader } from './grader';
import { customerRole, firstChoice, usableChoices } from './models';

/** A model that an eval needs besides the agent's. */
export interface EvalNeed {
  say: string;
  /** Whether nothing that is connected will do, so that it can't run yet. */
  missing: boolean;
}

/** What to say of the models that an eval needs, by what is connected, or null when there is nothing to do. */
export function evalNeed(entry: CatalogEntry, status: Status | null): EvalNeed | null {
  if (status === null || entry.cantRun !== null) return null;
  if (entry.couldLookAdversarial !== null) {
    const usable = RUN_ON.some(
      (on) => usableChoices('grader', entry.publishedGrader, status, on).length > 0,
    );
    return usable
      ? null
      : { say: 'Needs an API key or a model on this computer', missing: hasGrader(entry) };
  }
  if (entry.publishedUserModel !== null) {
    const role = customerRole(entry);
    const usable = usableChoices(role, entry.publishedUserModel, status);
    if (usable.some((c) => cliOf(c.value) === null)) return null;
    if (usable.length > 0)
      return { say: 'Its customer needs an API key or your Claude Code', missing: false };
    const cli = role === 'customer' ? 'Claude Code, ' : '';
    return {
      say: `Its customer needs ${cli}an API key or a model on this computer`,
      missing: true,
    };
  }
  if (!hasGrader(entry) || usableChoices('grader', entry.publishedGrader, status).length > 0)
    return null;
  return {
    say: 'Its grader needs Claude Code, Codex, an API key or a model on this computer',
    missing: true,
  };
}

/** Whether an eval can run with what is connected, as far as the app knows. */
export const canRunNow = (entry: CatalogEntry, status: Status | null): boolean =>
  entry.cantRun === null && evalNeed(entry, status)?.missing !== true;

/** What the customer is and what the person can do, where no model can play them yet. */
export function customerHelp(entry: CatalogEntry, status: Status, on: RunOn | null): string {
  const role = customerRole(entry);
  const first = firstChoice(role, entry.publishedUserModel, status, on);
  const ways: string[] = [];
  if (first) ways.push(cliOf(first.value) ? 'use your own Claude Code' : `use ${first.name}`);
  else if (role === 'customer' && on === null) ways.push('set up Claude Code');
  if (on !== 'local') ways.push('add an API key');
  ways.push('start a model on this computer');
  return `Your agent talks with a customer in this eval, and a model has to play them. You can ${ways.join(', ')} or choose another eval.`;
}

/** A line for a run whose customer isn't the published results' one, or null. */
export function customerNote(customer: string, published: string | null): string | null {
  if (published === null || customer === '' || sameGrader(customer, published)) return null;
  const cli =
    cliOf(customer) === null
      ? ''
      : " Claude Code can't be set to the temperature of 0 that the eval asks for.";
  return `Published results had ${published} as the customer, so the scores may not compare.${cli}`;
}
