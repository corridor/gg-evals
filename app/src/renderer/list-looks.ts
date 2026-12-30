import type { ModelLists, Outcome, Status } from '../shared/api';

/** What is known of the models there are now: the last answer, or null, and whether one is waited for. */
export interface Listed {
  lists: Outcome<ModelLists> | null;
  asking: boolean;
}

/**
 * Asks for the lists of models. `keysAre` is told which keys there are: once they changed, the lists are from before, so
 * they are dropped, and so is an answer still out, which is asked for again.
 */
export function listLooks(
  ask: () => Promise<Outcome<ModelLists>>,
  tell: (now: Listed) => void,
): { look: () => void; keysAre: (keys: string) => void } {
  let keys: string | null = null;
  let lists: Outcome<ModelLists> | null = null;
  let out: object | null = null;
  const look = () => {
    const mine = {};
    out = mine;
    tell({ lists, asking: true });
    void ask().then((said) => {
      if (out !== mine) return;
      out = null;
      lists = said;
      tell({ lists, asking: false });
    });
  };
  return {
    look,
    keysAre: (now) => {
      const changed = keys !== null && keys !== now;
      keys = now;
      if (!changed) return;
      lists = null;
      if (out) look();
      else tell({ lists, asking: false });
    },
  };
}

/** What the lists of models depend on: the folder, and each key that was added in the app, or null when it isn't known. */
export const listsFrom = (repo: string | null, status: Status | null): string | null =>
  status && JSON.stringify([repo, status.added?.keys.map((k) => [k.provider, k.revision])]);
