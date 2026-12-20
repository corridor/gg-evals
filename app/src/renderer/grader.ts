import type { Status } from '../shared/api';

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
