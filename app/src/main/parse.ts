import type {
  CatalogEntry,
  FindResult,
  FoundAgent,
  OutOfReach,
  PublishedScore,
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

function shortText(max: number) {
  return (v: unknown, at: string): string => {
    const t = text(v, at);
    // Characters as Python counts them, so the engine's own limits are the same here.
    if (t === '' || [...t].length > max) fail(at, `text of 1 to ${String(max)} characters`);
    return t;
  };
}

function https(v: unknown, at: string): string {
  const t = text(v, at);
  let url: URL | null = null;
  try {
    url = t.length <= 2048 ? new URL(t) : null;
  } catch {
    url = null;
  }
  if (url?.protocol !== 'https:' || url.username !== '' || url.password !== '')
    fail(at, 'an https link');
  return url.href;
}

function day(v: unknown, at: string): string {
  const t = text(v, at);
  const d = /^\d{4}-\d{2}-\d{2}$/.test(t) ? new Date(`${t}T00:00:00Z`) : null;
  if (!d || Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== t) fail(at, 'a date');
  return t;
}

const MAX_PUBLISHED = 100;

function publishedScore(v: unknown, at: string): PublishedScore {
  const o = object(v, at);
  return {
    who: shortText(80)(o.who, `${at}.who`),
    score: fraction(o.score, `${at}.score`),
    setup: shortText(80)(o.setup, `${at}.setup`),
    source: https(o.source, `${at}.source`),
    readOn: day(o.read_on, `${at}.read_on`),
    also: optional(shortText(60))(o.also, `${at}.also`),
  };
}

// An engine from before published scores has neither field, which means it lists none.
function publishedScores(v: unknown, at: string): PublishedScore[] {
  const scores = list(publishedScore, true)(v, at);
  if (scores.length > MAX_PUBLISHED) fail(at, `at most ${String(MAX_PUBLISHED)} scores`);
  return scores;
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
    publishedUserModel: optionalText(o.published_user_model, `${at}.published_user_model`),
    note: optionalText(o.note, `${at}.note`),
    published: publishedScores(o.published, `${at}.published`),
    publishedNote: optional(shortText(300))(o.published_note, `${at}.published_note`),
  };
}

export const parseCatalog = (doc: unknown): CatalogEntry[] => list(catalogEntry)(doc, 'catalog');

function foundAgent(v: unknown, at: string): FoundAgent {
  const o = object(v, at);
  return {
    name: text(o.name, `${at}.name`),
    type: text(o.type, `${at}.type`),
    about: optionalText(o.about, `${at}.about`),
  };
}

function outOfReach(v: unknown, at: string): OutOfReach {
  const o = object(v, at);
  return {
    file: text(o.file, `${at}.file`),
    line: count(o.line, `${at}.line`),
    why: text(o.why, `${at}.why`),
  };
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
    model: text(o.model, 'model'),
    read: textsOrNone(o.read, 'read'),
    suggestions: list(suggestion)(o.suggestions, 'suggestions'),
  };
}

function fraction(v: unknown, at: string): number {
  if (typeof v !== 'number' || !Number.isFinite(v) || v < 0 || v > 1)
    fail(at, 'a number from 0 to 1');
  return v;
}

function likely(v: unknown, at: string): [number, number] | null {
  if (v === null || v === undefined) return null;
  if (!Array.isArray(v) || v.length !== 2) fail(at, 'a pair of numbers');
  const low = fraction(v[0], `${at}[0]`);
  const high = fraction(v[1], `${at}[1]`);
  if (low > high) fail(at, 'low then high');
  return [low, high];
}

function scores(v: unknown, at: string): Score[] {
  const o = object(v, at);
  const all = Object.entries(o).map(([name, n]) => ({ name, count: count(n, `${at}.${name}`) }));
  return [...all.filter((s) => s.name === 'correct'), ...all.filter((s) => s.name !== 'correct')];
}

/** One run, from `run` or from the list `results` gives. `at` names it in errors. */
export function parseRun(doc: unknown, at = ''): RunResult {
  const o = object(doc, at || 'run');
  const f = (field: string) => (at ? `${at}.${field}` : field);
  return {
    evalId: text(o.eval, f('eval')),
    agent: text(o.agent, f('agent')),
    when: text(o.when, f('when')),
    scores: scores(o.scores, f('scores')),
    graded: count(o.graded, f('graded')),
    likely: likely(o.likely, f('likely')),
    errors: textsOrNone(o.errors, f('errors')),
    grader: optionalText(o.grader, f('grader')),
    publishedGrader: optionalText(o.published_grader, f('published_grader')),
    userModel: optionalText(o.user_model, f('user_model')),
    publishedUserModel: optionalText(o.published_user_model, f('published_user_model')),
    note: optionalText(o.note, f('note')),
    agentTokens: optionalCount(o.agent_tokens, f('agent_tokens')),
    graderTokens: optionalCount(o.grader_tokens, f('grader_tokens')),
    userTokens: optionalCount(o.user_tokens, f('user_tokens')),
    fullRunTokens: optionalCount(o.full_run_tokens, f('full_run_tokens')),
    evalTasks: count(o.eval_tasks, f('eval_tasks')),
    log: text(o.log, f('log')),
  };
}

export const parseResults = (doc: unknown): RunResult[] =>
  list((v, at) => parseRun(v, at))(doc, 'results');
