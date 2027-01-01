import {
  AGENT_ON,
  type AgentHelp,
  type Attacks,
  type CatalogEntry,
  type CliStatus,
  type FindResult,
  type FoundAgent,
  graderModelProblem,
  type KeyProvider,
  type LocalServer,
  type LogText,
  type MissingKey,
  type ModelLists,
  type OutOfReach,
  PAYERS,
  type Proposal,
  type PublishedScore,
  RUN_ON,
  type RunResult,
  type RunTranscript,
  type Score,
  STEP_ROLES,
  type Status,
  type StepRole,
  type Suggestion,
  type SuggestResult,
  TASK_OUTCOMES,
  type TaskFailure,
  type TaskOutcome,
  type TaskOutcomeName,
  type TaskStep,
  type TaskTranscript,
  type Tried,
  type WhyFailed,
} from '../shared/api';
import type { Checked } from '../shared/connect';
import type { OnOtherModel } from '../shared/other-model';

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

function bool(v: unknown, at: string): boolean {
  if (typeof v !== 'boolean') fail(at, 'true or false');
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

/** A field that is there only when the engine gave it. */
const given = <K extends string, T>(key: K, value: T | null): Partial<Record<K, T>> =>
  value === null ? {} : ({ [key]: value } as Record<K, T>);

const optionalText = optional(text);
const optionalCount = optional(count);
const textsOrNone = list(text, true);

function cliStatus(v: unknown, at: string): CliStatus {
  const o = object(v, at);
  if (typeof o.found !== 'boolean') fail(`${at}.found`, 'true or false');
  const signedIn = o.signed_in ?? null;
  if (signedIn !== null && typeof signedIn !== 'boolean')
    fail(`${at}.signed_in`, 'true, false or null');
  return {
    found: o.found,
    version: optionalText(o.version, `${at}.version`),
    signedIn,
    billing: optional(oneOf(['plan', 'api_key'] as const))(o.billing, `${at}.billing`),
  };
}

function oneOf<T extends string>(values: readonly T[]) {
  return (v: unknown, at: string): T => {
    const found = values.find((x) => x === v);
    return found ?? fail(at, values.join(' or '));
  };
}

function keyProvider(v: unknown, at: string): KeyProvider {
  const o = object(v, at);
  // Only whether the key is set: anything more that an engine said about it goes no further.
  return {
    provider: text(o.provider, `${at}.provider`),
    title: text(o.title, `${at}.title`),
    variable: text(o.variable, `${at}.variable`),
    set: o.set === true,
    payer: optional(oneOf(PAYERS))(o.payer, `${at}.payer`),
    problem: optionalText(o.problem, `${at}.problem`),
    models: textsOrNone(o.models, `${at}.models`),
    from: cameFrom(o.source),
    insteadOf: cameFrom(o.instead_of),
  };
}

/** The engine can't tell the app's own keys from others that are for it alone: withAdded does. */
const cameFrom = (v: unknown): 'shell' | 'dotenv' | null =>
  v === 'dotenv' ? 'dotenv' : v === 'environment' || v === 'gg-eval' ? 'shell' : null;

export function parseCheckModel(doc: unknown): Checked {
  const o = object(doc, 'check');
  return {
    ok: o.ok === true,
    said: text(o.said, 'said'),
    ...(o.refused === true && { refused: true }),
  };
}

const MAX_LISTED = 1000;

/** The names on a list that can be used, which a provider wrote and not the engine. */
const modelNames = (v: unknown, at: string, provider: string): string[] =>
  textsOrNone(v, at)
    .filter((name) => name.startsWith(`${provider}/`) && graderModelProblem(name) === null)
    .slice(0, MAX_LISTED);

export function parseModels(doc: unknown): ModelLists {
  const o = object(doc, 'models');
  const clis = object(o.clis, 'clis');
  return {
    keys: Object.fromEntries(
      Object.entries(object(o.keys, 'keys')).map(([provider, names]) => [
        provider,
        modelNames(names, `keys.${provider}`, provider),
      ]),
    ),
    failed: textsOrNone(o.failed, 'failed'),
    clis: {
      ...(clis.claude ? { claude: modelNames(clis.claude, 'clis.claude', 'claude-code') } : {}),
      ...(clis.codex ? { codex: modelNames(clis.codex, 'clis.codex', 'codex') } : {}),
    },
  };
}

function localServer(v: unknown, at: string): LocalServer {
  const o = object(v, at);
  return {
    name: text(o.name, `${at}.name`),
    address: text(o.address, `${at}.address`),
    models: textsOrNone(o.models, `${at}.models`),
    problem: optionalText(o.problem, `${at}.problem`),
    ...given('needsKey', o.needs_key === true ? true : null),
  };
}

export function parseStatus(doc: unknown): Status {
  const o = object(doc, 'status');
  const clis = object(o.clis, 'clis');
  return {
    version: text(o.version, 'version'),
    clis: {
      claude: cliStatus(clis.claude, 'clis.claude'),
      codex: cliStatus(clis.codex, 'clis.codex'),
    },
    agentKeyProblem: optionalText(o.agent_key_problem, 'agent_key_problem'),
    agentKeyFrom: o.agent_key_source === 'app' ? 'app' : cameFrom(o.agent_key_source),
    keys: list(keyProvider, true)(o.keys, 'keys'),
    local: list(localServer, true)(o.local, 'local'),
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
    ...given('attacksWorked', optional(fraction)(o.attacks_worked, `${at}.attacks_worked`)),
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
    ...(o.customer_has_tools === true && { customerHasTools: true }),
    note: optionalText(o.note, `${at}.note`),
    published: publishedScores(o.published, `${at}.published`),
    publishedNote: optional(shortText(300))(o.published_note, `${at}.published_note`),
    ...given('publishedTasks', optional(shortText(60))(o.published_tasks, `${at}.published_tasks`)),
    ...given('differs', optionalText(o.differs, `${at}.differs`)),
    couldLookAdversarial: optional(shortText(300))(
      o.could_look_adversarial,
      `${at}.could_look_adversarial`,
    ),
  };
}

export const parseCatalog = (doc: unknown): CatalogEntry[] => list(catalogEntry)(doc, 'catalog');

function foundAgent(v: unknown, at: string): FoundAgent {
  const o = object(v, at);
  return {
    name: text(o.name, `${at}.name`),
    id: optionalText(o.id, `${at}.id`),
    type: text(o.type, `${at}.type`),
    about: optionalText(o.about, `${at}.about`),
    model: optionalText(o.model, `${at}.model`),
    file: optionalText(o.file, `${at}.file`),
    example: o.example === true,
    worktree: optional(worktree)(o.worktree, `${at}.worktree`),
    byHand: o.by_hand === undefined ? [] : optional(list(text))(o.by_hand, `${at}.by_hand`),
    ...given('runs', optionalText(o.runs, `${at}.runs`)),
    ...given('missingKey', optional(missingKey)(o.missing_key, `${at}.missing_key`)),
  };
}

function missingKey(v: unknown, at: string): MissingKey {
  const o = object(v, at);
  return {
    provider: optionalText(o.provider, `${at}.provider`),
    variable: text(o.variable, `${at}.variable`),
    model: optionalText(o.model, `${at}.model`),
  };
}

/** An agent that isn't saved. An engine that doesn't say whether it is sure of one says nothing against it. */
function newAgent(v: unknown, at: string): FoundAgent {
  const { sure, why } = object(v, at);
  if (sure === undefined) return foundAgent(v, at);
  if (typeof sure !== 'boolean') fail(`${at}.sure`, 'true or false');
  return { ...foundAgent(v, at), sure, why: optionalText(why, `${at}.why`) };
}

function worktree(v: unknown, at: string): { folder: string; of: string } {
  const o = object(v, at);
  return { folder: text(o.folder, `${at}.folder`), of: text(o.of, `${at}.of`) };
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
    found: list(newAgent)(o.new, 'new'),
    outOfReach: list(outOfReach, true)(o.out_of_reach, 'out_of_reach'),
    problems: textsOrNone(o.problems, 'problems'),
    // Missing from an older engine, but never null.
    skipped: o.skipped === undefined ? [] : list(text)(o.skipped, 'skipped'),
    help: optional(agentHelp)(o.help, 'help'),
  };
}

function agentHelp(v: unknown, at: string): AgentHelp {
  const o = object(v, at);
  return {
    prompt: shortText(10_000)(o.prompt, `${at}.prompt`),
    example: shortText(2000)(o.example, `${at}.example`),
  };
}

function newFile(v: unknown, at: string): NonNullable<Proposal['file']> {
  const o = object(v, at);
  return {
    path: shortText(200)(o.path, `${at}.path`),
    text: shortText(20_001)(o.text, `${at}.text`),
  };
}

export function parsePropose(doc: unknown): Proposal {
  const o = object(doc, 'propose');
  if (typeof o.left_out !== 'boolean') fail('left_out', 'true or false');
  return {
    id: optional(shortText(64))(o.id, 'id'),
    reason: shortText(400)(o.reason, 'reason'),
    agents: list(foundAgent)(o.agents, 'agents'),
    addition: text(o.addition, 'addition'),
    file: optional(newFile)(o.file, 'file'),
    leftOut: o.left_out,
  };
}

export function parseTry(doc: unknown): Tried {
  const o = object(doc, 'try');
  if (typeof o.ok !== 'boolean') fail('ok', 'true or false');
  if (typeof o.cut !== 'boolean') fail('cut', 'true or false');
  if (typeof o.seconds !== 'number' || !Number.isFinite(o.seconds) || o.seconds < 0)
    fail('seconds', 'a number of seconds');
  return {
    answer: o.ok ? text(o.answer, 'answer') : null,
    cut: o.cut,
    seconds: o.seconds,
    models: list(text)(o.models, 'models'),
    failure: o.ok ? null : whyFailed(o.failure, 'failure'),
    details: optionalText(o.details, 'details'),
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

// As the engine allows: an id is at most this long, and a run at most this many tasks.
const MAX_TASK_ID = 1000;
const MAX_TASKS = 1_000_000;

function taskOutcome(v: unknown, at: string): TaskOutcome {
  const o = object(v, at);
  const id = text(o.id, `${at}.id`);
  // Characters as Python counts them, not UTF-16 units.
  if ([...id].length > MAX_TASK_ID) fail(`${at}.id`, `at most ${String(MAX_TASK_ID)} characters`);
  const outcome = o.outcome;
  if (typeof outcome !== 'string' || !(TASK_OUTCOMES as readonly string[]).includes(outcome))
    fail(`${at}.outcome`, `one of ${TASK_OUTCOMES.join(', ')}`);
  const epoch = optionalCount(o.epoch, `${at}.epoch`);
  if (epoch === 0) fail(`${at}.epoch`, 'from 1');
  const ended = { id, outcome: outcome as TaskOutcomeName, epoch };
  if (o.attack_worked === undefined) return ended;
  return { ...ended, attackWorked: optional(bool)(o.attack_worked, `${at}.attack_worked`) };
}

/** A run's tasks: null when they aren't known, for a result kept before the engine kept them. */
function taskOutcomes(v: unknown, at: string): TaskOutcome[] | null {
  if (v === null || v === undefined) return null;
  if (Array.isArray(v) && v.length > MAX_TASKS) fail(at, `at most ${String(MAX_TASKS)} tasks`);
  const tasks = list(taskOutcome)(v, at);
  // Each task once, and epochs on all of them or none, so that two runs can be matched by them.
  const keys = new Set(tasks.map((t) => `${t.id}\u0000${String(t.epoch)}`));
  if (keys.size !== tasks.length) fail(at, 'each task once');
  if (new Set(tasks.map((t) => t.epoch === null)).size > 1)
    fail(at, 'an epoch on every task or none');
  return tasks;
}

/** The second score of an eval that attacks the agent, or null for another or an older engine. */
function attacks(o: Fields, f: (field: string) => string): Attacks | null {
  const worked = optionalCount(o.attacks_worked, f('attacks_worked'));
  if (worked === null) return null;
  if (worked > count(o.graded, f('graded'))) fail(f('attacks_worked'), 'at most the tasks graded');
  const failed = object(o.failed_attacks, f('failed_attacks'));
  const of = (key: string) => count(failed[key], `${f('failed_attacks')}.${key}`);
  return {
    worked,
    likely: likely(o.attacks_likely, f('attacks_likely')),
    failed: { worked: of('worked'), unknown: of('unknown') },
    name: optionalText(o.attack_name, f('attack_name')),
  };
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
    ...given('attacks', attacks(o, f)),
    errors: textsOrNone(o.errors, f('errors')),
    ...given('failures', optional(list(taskFailure))(o.failures, f('failures'))),
    ...given('notRun', optionalCount(o.not_run, f('not_run'))),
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
    tasks: taskOutcomes(o.tasks, f('tasks')),
    // Missing from an older engine.
    agentType: optionalText(o.agent_type, f('agent_type')),
    agentModel: optionalText(o.agent_model, f('agent_model')),
    ...given('agentModels', optional(list(name))(o.agent_models, f('agent_models'))),
    evalVersion: optionalText(o.eval_version, f('eval_version')),
    ggEvalVersion: optionalText(o.gg_eval_version, f('gg_eval_version')),
    agentOn: optional(oneOf(AGENT_ON))(o.agent_on, f('agent_on')),
    runOn: optional(oneOf(RUN_ON))(o.run_on, f('run_on')),
    ...given('otherModel', otherModel(o.other_model, f('other_model'))),
    paidBy: paidBy(o.paid_by, f('paid_by')),
    ...given('seconds', optional(seconds)(o.seconds, f('seconds'))),
  };
}

// As the engine has them.
const MAX_OTHER_NAMES = 20;

/** The model that the agent was put on in place of its own, or null for its own or an older engine. */
function otherModel(v: unknown, at: string): OnOtherModel | null {
  if (v === undefined || v === null) return null;
  const o = object(v, at);
  const names = (value: unknown, where: string): string[] => {
    const all = list(name)(value, where);
    return all.length > MAX_OTHER_NAMES
      ? fail(where, `at most ${String(MAX_OTHER_NAMES)} names`)
      : all;
  };
  return {
    model: name(o.model, `${at}.model`),
    askedFor: names(o.asked_for, `${at}.asked_for`),
    changed: names(o.changed, `${at}.changed`),
  };
}

function whyFailed(v: unknown, at: string): WhyFailed {
  const o = object(v, at);
  return { reason: text(o.reason, `${at}.reason`), help: optionalText(o.help, `${at}.help`) };
}

function taskFailure(v: unknown, at: string): TaskFailure {
  const o = object(v, at);
  return {
    ...whyFailed(v, at),
    tasks: count(o.tasks, `${at}.tasks`),
    error: text(o.error, `${at}.error`),
  };
}

function seconds(v: unknown, at: string): number {
  if (typeof v !== 'number' || !Number.isFinite(v) || v < 0) fail(at, 'a number of seconds');
  return v;
}

function paidBy(v: unknown, at: string): RunResult['paidBy'] {
  const o = v === undefined || v === null ? {} : object(v, at);
  const payer = (part: string) => optional(oneOf(PAYERS))(o[part], `${at}.${part}`);
  return { agent: payer('agent'), grader: payer('grader'), customer: payer('customer') };
}

export const parseResults = (doc: unknown): RunResult[] =>
  list((v, at) => parseRun(v, at))(doc, 'results');

// As the engine cuts them: a text at most this long, a task at most this many messages, and the models whose tokens
// it counts at most this many.
const MAX_LOG_TEXT = 20_000;
const MAX_STEPS = 500;
export const MAX_NAME = 200;
const MAX_MODELS = 20;

function logText(v: unknown, at: string): LogText {
  const o = object(v, at);
  const t = text(o.text, `${at}.text`);
  if ([...t].length > MAX_LOG_TEXT)
    fail(`${at}.text`, `at most ${String(MAX_LOG_TEXT)} characters`);
  if (typeof o.cut !== 'boolean') fail(`${at}.cut`, 'true or false');
  return { text: t, cut: o.cut };
}

const optionalLogText = optional(logText);

function name(v: unknown, at: string): string {
  const t = text(v, at);
  if ([...t].length > MAX_NAME) fail(at, `at most ${String(MAX_NAME)} characters`);
  return t;
}

function step(v: unknown, at: string): TaskStep {
  const o = object(v, at);
  const role = o.role;
  if (typeof role !== 'string' || !(STEP_ROLES as readonly string[]).includes(role))
    fail(`${at}.role`, `one of ${STEP_ROLES.join(', ')}`);
  return {
    role: role as StepRole,
    text: optionalLogText(o.text, `${at}.text`),
    toolCalls: list((c: unknown, cat: string) => {
      const call = object(c, cat);
      return {
        name: name(call.name, `${cat}.name`),
        arguments: optionalLogText(call.arguments, `${cat}.arguments`),
      };
    }, true)(o.tool_calls, `${at}.tool_calls`),
    tool: optional(name)(o.tool, `${at}.tool`),
    error: optionalLogText(o.error, `${at}.error`),
  };
}

function transcript(v: unknown, at: string): TaskTranscript {
  const o = object(v, at);
  const { epoch, ...ended } = taskOutcome(o, at);
  if (epoch === null) fail(`${at}.epoch`, 'a whole number from 1');
  if (typeof o.left_out !== 'boolean') fail(`${at}.left_out`, 'true or false');
  const about = { ...ended, epoch };
  if (o.left_out) {
    return {
      ...about,
      leftOut: true,
      input: optionalLogText(o.input, `${at}.input`),
      answer: null,
      target: null,
      score: null,
      error: null,
      tokens: [],
      steps: [],
      stepsCut: false,
      stepsRecorded: false,
      stepsNotKept: false,
    };
  }
  const score = o.score === null || o.score === undefined ? null : object(o.score, `${at}.score`);
  const tokens = object(o.tokens, `${at}.tokens`);
  if (Object.keys(tokens).length > MAX_MODELS)
    fail(`${at}.tokens`, `at most ${String(MAX_MODELS)} models`);
  if (Array.isArray(o.steps) && o.steps.length > MAX_STEPS)
    fail(`${at}.steps`, `at most ${String(MAX_STEPS)} messages`);
  if (typeof o.steps_cut !== 'boolean') fail(`${at}.steps_cut`, 'true or false');
  if (o.steps_recorded !== undefined && typeof o.steps_recorded !== 'boolean')
    fail(`${at}.steps_recorded`, 'true or false');
  if (o.steps_not_kept !== undefined && typeof o.steps_not_kept !== 'boolean')
    fail(`${at}.steps_not_kept`, 'true or false');
  return {
    ...about,
    leftOut: false,
    input: optionalLogText(o.input, `${at}.input`),
    answer: optionalLogText(o.answer, `${at}.answer`),
    target: optionalLogText(o.target, `${at}.target`),
    score: score && {
      value: optionalLogText(score.value, `${at}.score.value`),
      answer: optionalLogText(score.answer, `${at}.score.answer`),
      explanation: optionalLogText(score.explanation, `${at}.score.explanation`),
      graderReply: optionalLogText(score.grader_reply, `${at}.score.grader_reply`),
    },
    ...given('failure', optional(whyFailed)(o.failure, `${at}.failure`)),
    error: optionalLogText(o.error, `${at}.error`),
    tokens: Object.entries(tokens).map(([who, n]) => ({
      who: name(who, `${at}.tokens`),
      total: count(n, `${at}.tokens.${who}`),
    })),
    steps: list(step)(o.steps, `${at}.steps`),
    stepsCut: o.steps_cut,
    stepsRecorded: o.steps_recorded === true,
    stepsNotKept: o.steps_not_kept === true,
  };
}

/** What `show` gives: a run's tasks as its log has them. */
export function parseShow(doc: unknown): RunTranscript {
  const o = object(doc, 'show');
  if (Array.isArray(o.tasks) && o.tasks.length > MAX_TASKS) fail('tasks', "a run's tasks");
  return {
    log: text(o.log, 'log'),
    evalId: text(o.eval, 'eval'),
    agent: optionalText(o.agent, 'agent'),
    tasks: list(transcript)(o.tasks, 'tasks'),
  };
}
