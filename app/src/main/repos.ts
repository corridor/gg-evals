import fs from 'node:fs';
import path from 'node:path';

const KEEP = 5;

function isFolder(p: string): boolean {
  try {
    return fs.statSync(p).isDirectory();
  } catch {
    return false;
  }
}

/**
 * The repositories the person chose in the folder dialog, most recent first. The engine is only
 * ever pointed at one of these.
 */
export class RepoStore {
  private recent: string[];

  constructor(private readonly file: string) {
    this.recent = this.read();
  }

  list(): string[] {
    this.recent = this.recent.filter(isFolder);
    return [...this.recent];
  }

  remember(folder: string): string[] {
    const resolved = path.resolve(folder);
    this.recent = [resolved, ...this.recent.filter((p) => p !== resolved)].slice(0, KEEP);
    this.write();
    return this.list();
  }

  /** Forgets every folder but `keep`, the one open in the window, so what it is doing still works. */
  clear(keep: string | null): string[] {
    this.recent = keep !== null && this.recent.includes(keep) ? [keep] : [];
    this.write();
    return this.list();
  }

  /** Takes one folder off the list. Nothing in the folder is touched. */
  forget(folder: unknown): string[] {
    this.recent = this.recent.filter((p) => p !== folder);
    this.write();
    return this.list();
  }

  /** Returns the folder if it's one the person chose and it still exists, or null. */
  allowed(folder: unknown): string | null {
    if (typeof folder !== 'string') return null;
    return this.recent.includes(folder) && isFolder(folder) ? folder : null;
  }

  private read(): string[] {
    try {
      const saved = JSON.parse(fs.readFileSync(this.file, 'utf8')) as { recentRepos?: unknown };
      if (!Array.isArray(saved.recentRepos)) return [];
      return saved.recentRepos
        .filter((p): p is string => typeof p === 'string' && path.isAbsolute(p))
        .slice(0, KEEP);
    } catch {
      return [];
    }
  }

  private write(): void {
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      fs.writeFileSync(this.file, JSON.stringify({ recentRepos: this.recent }, null, 2));
    } catch {
      // Not remembering the list is no reason to stop.
    }
  }
}
