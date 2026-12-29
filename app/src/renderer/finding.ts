/** Why the agents of a repository are being looked for. */
export type FindReason = 'open' | 'again' | 'saved' | 'removed';

/** What is going on while the agents already found stay on the screen. */
export const refreshText = (why: FindReason): string =>
  why === 'saved'
    ? 'Saved to gg-eval.yaml. Updating the list…'
    : why === 'removed'
      ? 'Removed from gg-eval.yaml. Updating the list…'
      : 'Looking through the repository again…';
