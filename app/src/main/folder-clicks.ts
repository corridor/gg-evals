import { randomBytes } from 'node:crypto';

interface Click {
  repo: string;
  agent: string;
  /** The engine's own code for the question that the page shows. */
  agree: string;
}

/**
 * What the page's one button that says "running this runs code from this folder" stands for. The page gets a token and
 * never the engine's code, so it can only answer a question that the engine asked and the main process gave it. Only the
 * newest token counts, and only once.
 */
export class FolderClicks {
  private last: (Click & { token: string }) | null = null;

  offer(click: Click): string {
    const token = randomBytes(24).toString('base64url');
    this.last = { ...click, token };
    return token;
  }

  /** The engine's code that a click agreed to, or null when the person has to be asked. Spends the token. */
  take(token: unknown, repo: string, agent: string): string | null {
    const { last } = this;
    if (last === null || token !== last.token) return null;
    this.last = null;
    return last.repo === repo && last.agent === agent ? last.agree : null;
  }

  forget(repo: unknown): void {
    if (this.last?.repo === repo) this.last = null;
  }
}
