import type { FoundAgent, Meant, Outcome } from '../shared/api';

/** Agents being saved to gg-eval.yaml, and those saved here that the next find will list. */
export interface Saving {
  pending: string[];
  done: string[];
}

/** Agents being saved, and how it went, once it has. */
export interface Adding {
  names: string[];
  outcome: Outcome<null> | null;
  /** Whether the person typed it, rather than chose it. */
  typed?: boolean;
}

export const NOT_SAVING: Saving = { pending: [], done: [] };

/** The agents that names meant in the list the person chose them from, for the engine to check that they still do. */
export const meant = (names: string[], found: FoundAgent[]): Meant[] =>
  names.map((name) => ({ name, id: found.find((a) => a.name === name)?.id ?? null }));

/** Of the names to save, those to send: none already being saved, saved here, or listed. */
export const toSend = (names: string[], s: Saving, listed: string[]): string[] =>
  names.filter((n) => !s.pending.includes(n) && !s.done.includes(n) && !listed.includes(n));

export const started = (s: Saving, names: string[]): Saving => ({
  ...s,
  pending: [...s.pending, ...names],
});

/** One removed from gg-eval.yaml can be saved again. */
export const forgotten = (s: Saving, name: string): Saving => ({
  ...s,
  done: s.done.filter((n) => n !== name),
});

export const finished = (s: Saving, names: string[], ok: boolean): Saving => ({
  pending: s.pending.filter((n) => !names.includes(n)),
  done: ok ? [...s.done, ...names] : s.done,
});
