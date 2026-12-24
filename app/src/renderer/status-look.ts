import type { Outcome, Status } from '../shared/api';

/**
 * Looks again each time the person comes back to the window, whatever was wrong before: they may have signed in or out,
 * or started what runs their models. Returns a function that stops it.
 */
export function lookOnReturn(window: EventTarget, look: () => void): () => void {
  window.addEventListener('focus', look);
  return () => {
    window.removeEventListener('focus', look);
  };
}

/**
 * Asks for the status one look at a time: a second ask about the same repository while one is out waits for that one.
 * Once another repository is asked about, the answer still out about the one before is dropped. So is one from before
 * something was added or removed, which a `fresh` ask is made after.
 */
export function statusLooks(
  ask: (repo: string | null) => Promise<Outcome<Status>>,
  tell: (outcome: Outcome<Status>) => void,
): (repo: string | null, fresh?: boolean) => Promise<void> {
  let out: { repo: string | null; done: Promise<void> } | null = null;
  return (repo, fresh = false) => {
    if (out?.repo === repo && !fresh) return out.done;
    const look = { repo, done: Promise.resolve() };
    look.done = ask(repo).then((outcome) => {
      if (out !== look) return;
      out = null;
      tell(outcome);
    });
    out = look;
    return look.done;
  };
}
