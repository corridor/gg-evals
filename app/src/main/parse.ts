import type {
  CatalogEntry,
  FindResult,
  FoundAgent,
  OutOfReach,
  RunResult,
  Score,
  Status,
  Suggestion,
  SuggestResult,
} from '../shared/api';

// Checks the shape of the engine's JSON, so the window never gets a value of the wrong type.

export class ShapeError extends Error {}

type Fields = Record<string, unknown>;

function fail(at: string, expected: string): never {
  throw new ShapeError(`${at} should be ${expected}`);
}

function object(v: unknown, at: string): Fields {
  if (typeof v !== 'object' || v === null || Array.isArray(v)) fail(at, 'an object');
  return v as Fields;
}

function text(v: unknown, at: string): string {
  if (typeof v !== 'string') fail(at, 'text');
  return v;
}

function count(v: unknown, at: string): number {
  if (typeof v !== 'number' || !Number.isInteger(v) || v < 0) fail(at, 'a whole number');
  return v;
}

function optional<T>(read: (v: unknown, at: string) => T) {
  return (v: unknown, at: string): T | null => (v === null || v === undefined ? null : read(v, at));
}

function list<T>(read: (v: unknown, at: string) => T, missingIsEmpty = false) {
  return (v: unknown, at: string): T[] => {
    if (missingIsEmpty && (v === null || v === undefined)) return [];
    if (!Array.isArray(v)) fail(at, 'a list');
    return v.map((item, i) => read(item, `${at}[${String(i)}]`));
  };
}

const optionalText = optional(text);
const optionalCount = optional(count);
const textsOrNone = list(text, true);

export function parseStatus(doc: unknown): Status {
  const o = object(doc, 'status');
  const login = object(o.gg_login, 'gg_login');
  if (typeof login.running !== 'boolean') fail('gg_login.running', 'true or false');
  return {
    version: text(o.version, 'version'),
    ggLogin: {
      running: login.running,
      clis: textsOrNone(login.clis, 'gg_login.clis'),
      start: optionalText(login.start, 'gg_login.start') ?? '',
    },
  };
}

function catalogEntry(v: unknown, at: string): CatalogEntry {
  const o = object(v, at);
  return {
    id: text(o.id, `${at}.id`),
    title: optionalText(o.title, `${at}.title`) ?? text(o.id, `${at}.id`),
    description: optionalText(o.description, `${at}.description`) ?? '',
    source: optionalText(o.source, `${at}.source`) ?? '',
    tasks: count(o.tasks, `${at}.tasks`),
    kind: text(o.kind, `${at}.kind`),
    needs: textsOrNone(o.needs, `${at}.needs`),
    tags: textsOrNone(o.tags, `${at}.tags`),
    licenses: textsOrNone(o.licenses, `${at}.licenses`),
    cantRun: optionalText(o.cant_run, `${at}.cant_run`),
    publishedGrader: optionalText(o.published_grader, `${at}.published_grader`),
    note: optionalText(o.note, `${at}.note`),
  };
}

export const parseCatalog = (doc: unknown): CatalogEntry[] => list(catalogEntry)(doc, 'catalog');

function foundAgent(v: unknown, at: string): FoundAgent {
  const o = object(v, at);
  return {
    name: text(o.name, `${at}.name`),
    type: text(o.type, `${at}.type`),
    about: optionalText(o.about, `${at}.about`) ?? '',
  };
}

function outOfReach(v: unknown, at: string): OutOfReach {
  const o = object(v, at);
  return { file: text(o.file, `${at}.file`), line: count(o.line, `${at}.line`), why: text(o.why, `${at}.why`) };
}

export function parseFind(doc: unknown): FindResult {
  const o = object(doc, 'find');
  return {
    listed: list(foundAgent)(o.listed, 'listed'),
    found: list(foundAgent)(o.new, 'new'),
    outOfReach: list(outOfReach, true)(o.out_of_reach, 'out_of_reach'),
    problems: textsOrNone(o.problems, 'problems'),
  };
}

function suggestion(v: unknown, at: string): Suggestion {
  const o = object(v, at);
  return {
    evalId: text(o.eval, `${at}.eval`),
    title: optionalText(o.title, `${at}.title`) ?? text(o.eval, `${at}.eval`),
    reason: optionalText(o.reason, `${at}.reason`) ?? '',
    cantRun: optionalText(o.cant_run, `${at}.cant_run`),
  };
}

export function parseSuggest(doc: unknown): SuggestResult {
  const o = object(doc, 'suggest');
  return {
    profile: text(o.profile, 'profile'),
    model: optionalText(o.model, 'model'),
    read: textsOrNone(o.read, 'read'),
    suggestions: list(suggestion)(o.suggestions, 'suggestions'),
  };
}

function scores(v: unknown): Score[] {
  const o = object(v, 'scores');
  const all = Object.entries(o).map(([name, n]) => ({ name, count: count(n, `scores.${name}`) }));
  return [...all.filter((s) => s.name === 'correct'), ...all.filter((s) => s.name !== 'correct')];
}

export function parseRun(doc: unknown): RunResult {
  const o = object(doc, 'run');
  return {
    evalId: text(o.eval, 'eval'),
    agent: text(o.agent, 'agent'),
    scores: scores(o.scores),
    graded: count(o.graded, 'graded'),
    errors: textsOrNone(o.errors, 'errors'),
    grader: text(o.grader, 'grader'),
    publishedGrader: optionalText(o.published_grader, 'published_grader'),
    note: optionalText(o.note, 'note'),
    agentTokens: optionalCount(o.agent_tokens, 'agent_tokens'),
    graderTokens: count(o.grader_tokens, 'grader_tokens'),
    fullRunTokens: optionalCount(o.full_run_tokens, 'full_run_tokens'),
    evalTasks: count(o.eval_tasks, 'eval_tasks'),
    log: text(o.log, 'log'),
  };
}
