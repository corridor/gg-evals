import type { CatalogEntry, Status } from '../shared/api';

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
    const clis = status?.ggLogin.clis ?? [];
    if (clis.includes('claude')) return 'Grader: Claude Code';
    if (clis.includes('codex')) return 'Grader: Codex';
    return 'Grader: gg-login';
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

/** What a run needs of gg-login: Claude Code or Codex, whichever it finds, and these CLIs in particular. */
export interface LoginNeeds {
  any: boolean;
  clis: string[];
}

/** The CLI that runs a gg-login model, as the engine picks it. */
const cliFor = (model: string): string => (model.startsWith('gpt-') ? 'codex' : 'claude');

/**
 * What a run needs of gg-login, as the engine checks it, or null for nothing. The default grader is whichever CLI
 * gg-login found; a gg-login grader needs the CLI that runs its model; a Claude Code agent needs Claude Code. An eval
 * that checks the work itself needs none of it, and the engine refuses Claude Code for it.
 */
export function loginNeeds(
  entry: Pick<CatalogEntry, 'kind'>,
  grader: string | null,
  agentType: string | null,
): LoginNeeds | null {
  if (!hasGrader(entry)) return null;
  const clis = agentType === 'claude-code' ? ['claude'] : [];
  const name = grader?.trim() ?? '';
  const model = /^gg-login\//i.exec(name) ? name.slice('gg-login/'.length) : null;
  if (model !== null && !clis.includes(cliFor(model))) clis.push(cliFor(model));
  const any = name === '';
  return any || clis.length > 0 ? { any, clis } : null;
}

/** Whether gg-login, as it is, holds a run back. */
export function loginBlocks(login: Status['ggLogin'], needs: LoginNeeds | null): boolean {
  if (needs === null) return false;
  if (!login.running || (needs.any && login.clis.length === 0)) return true;
  return !needs.clis.every((c) => login.clis.includes(c));
}

/**
 * Whether the Run card shows the gg-login guide: while gg-login isn't ready and the run needs it or the person asked
 * for it, and, once it is ready, until it is put away.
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
 * The grader to run a saved run again with. A result names the model that graded, not whether it was chosen: a
 * gg-login one is taken as the engine's own choice, which is what the person gets without choosing.
 */
export const againGrader = (grader: string | null): string | null =>
  grader !== null && /^gg-login\//i.test(grader) ? null : grader;
