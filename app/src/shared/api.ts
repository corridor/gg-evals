// What the engine returns, after the main process has checked its shape.

export interface Status {
  version: string;
  ggLogin: { running: boolean; clis: string[]; start: string };
}

export interface CatalogEntry {
  id: string;
  title: string;
  description: string;
  source: string;
  tasks: number;
  kind: string;
  needs: string[];
  tags: string[];
  licenses: string[];
  cantRun: string | null;
  publishedGrader: string | null;
  note: string | null;
}

export interface FoundAgent {
  name: string;
  type: string;
  about: string;
}

export interface OutOfReach {
  file: string;
  line: number;
  why: string;
}

export interface FindResult {
  listed: FoundAgent[];
  found: FoundAgent[];
  outOfReach: OutOfReach[];
  problems: string[];
}

export interface Suggestion {
  evalId: string;
  title: string;
  reason: string;
  cantRun: string | null;
}

export interface SuggestResult {
  profile: string;
  model: string | null;
  read: string[];
  suggestions: Suggestion[];
}

export interface Score {
  name: string;
  count: number;
}

export interface RunResult {
  evalId: string;
  agent: string;
  /** In the engine's order, with `correct` first. */
  scores: Score[];
  graded: number;
  errors: string[];
  grader: string;
  publishedGrader: string | null;
  note: string | null;
  agentTokens: number | null;
  graderTokens: number;
  fullRunTokens: number | null;
  evalTasks: number;
  log: string;
}

export type FailureReason = 'engine' | 'uv-missing' | 'cancelled' | 'invalid' | 'busy';

export type Outcome<T> =
  | { ok: true; value: T; warning?: string }
  | { ok: false; reason: FailureReason; error: string };

export type TaskCount = number | 'all';

/** The only way the window reaches the main process. One function per action. */
export interface GgEvalApi {
  status(): Promise<Outcome<Status>>;
  catalog(): Promise<Outcome<CatalogEntry[]>>;
  recentRepos(): Promise<string[]>;
  /** Opens the folder dialog. Resolves to null when the person cancels. */
  chooseRepo(): Promise<string | null>;
  find(repo: string): Promise<Outcome<FindResult>>;
  add(repo: string, names: string[]): Promise<Outcome<null>>;
  suggest(repo: string, agent: string, again: boolean): Promise<Outcome<SuggestResult>>;
  run(repo: string, evalId: string, agent: string, tasks: TaskCount): Promise<Outcome<RunResult>>;
  cancelRun(): Promise<void>;
  copyText(text: string): Promise<void>;
  openLink(url: string): Promise<void>;
  showLog(path: string): Promise<void>;
}

export const UV_INSTALL_URL = 'https://docs.astral.sh/uv/';
export const DEFAULT_TASKS = 5;
export const MAX_TASKS = 1_000_000;
