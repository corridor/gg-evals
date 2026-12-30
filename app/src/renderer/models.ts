import {
  type AgentOn,
  type CatalogEntry,
  CLAUDE_NAMES,
  CLIS,
  type CliName,
  cliOf,
  customerModelProblem,
  DEFAULT_GRADERS,
  graderModelProblem,
  type KeyProvider,
  type ModelLists,
  type Outcome,
  type Payer,
  type RunOn,
  type Status,
} from '../shared/api';
import type { OtherServer } from '../shared/connect';
import { CLI_NAMES, cliNames, readyFrom, usableClis } from './cli-setup';

/** The parts of a run that a model can be chosen for here. */
export type Role = 'grader' | 'customer' | 'customer with tools';

export const customerRole = (entry: Pick<CatalogEntry, 'customerHasTools'>): Role =>
  entry.customerHasTools ? 'customer with tools' : 'customer';

/** A part of a run in the Models section: which model it is, who pays for it, and what is in the way, if anything. */
export interface ModelRow {
  name: string;
  /** Said after "on": "your Claude plan". */
  pays: string | null;
  /** Why it can't be used, which holds the run back. */
  problem: string | null;
  /** What may be in the way, which only the engine can tell. */
  note: string | null;
}

export interface ModelChoice {
  value: string;
  name: string;
  about: string;
  /** Why it can't be used now, or null when it can. */
  problem: string | null;
  /** What to do about the problem: something to set up, by its name, or what to choose instead. Null when it says so. */
  fix: { setUp: string } | { instead: string } | null;
  recommended: boolean;
  /** One of many of a provider's, which only a search shows. */
  extra?: true;
}

export interface ModelGroup {
  title: string;
  choices: ModelChoice[];
  /** Said in place of choices when there are none. */
  empty: string | null;
}

const PLANS: Record<CliName, string> = { claude: 'your Claude plan', codex: 'your ChatGPT plan' };
// Inspect's providers that load a model here, unless a variable of theirs names a server.
const RUNS_HERE = ['vllm', 'sglang', 'llama-cpp-python', 'hf'];
/** As in openai/azure/MODEL, which is on an account at that cloud. */
const CLOUDS = ['azure', 'bedrock', 'vertex'];
const HERE = 'this computer, at no cost';

/** Why Claude Code or Codex can't have a role, however it is set up, or null when it can. */
function cantPlay(role: Role, cli: CliName): string | null {
  if (role === 'grader') return null;
  if (cli === 'codex')
    return "It adds instructions of its own to the customer's, and they can't be turned off.";
  return role === 'customer' ? null : "It can't be given the tools that this customer has.";
}

/**
 * Why a model can't be used for an eval that could look adversarial, or null when it can, as far as the app knows. The
 * engine has the whole rule. None that is, or can be, on a subscription, and none elsewhere when it is run locally.
 */
function barred(name: string, status: Status, on: RunOn | null): string | null {
  if (on === null) return null;
  if (cliOf(name) !== null) return SIGN_IN_BARRED;
  const [provider = '', ...rest] = name.split('/');
  const cloud = rest.length > 1 && CLOUDS.includes(rest[0] ?? '');
  const key = cloud ? undefined : status.keys.find((k) => k.provider === provider);
  if (key?.payer === 'plan') return `${key.variable} can be a Claude plan's.`;
  if (key?.payer === 'elsewhere') return `It's asked at another address than ${key.title}'s own.`;
  const here =
    isLocalName(name) || RUNS_HERE.includes(provider) || addedServer(name, status)?.here === true;
  // As in programs that offer a subscription as a server of models. The engine knows if Inspect loads one itself.
  if (
    (isLocalName(name) || provider.startsWith('openai-api')) &&
    rest.some((part, i) =>
      // Without the `my-` that comes before the name that the person gave a server.
      PLAN_MODEL.test(i === 0 && !isLocalName(name) ? part.replace(/^my-/, '') : part),
    )
  )
    return 'It has the name of Claude or ChatGPT, so it can be a subscription that a server passes on.';
  const elsewhere =
    !here || /^ollama\/.*[:-]cloud$/.test(name) || Boolean(serverOf(name, status)?.problem);
  return on === 'local' && elsewhere ? "It doesn't run on this computer." : null;
}

/** As the engine has it: at the start of a name. OpenAI's open models are called gpt-oss. */
const PLAN_MODEL =
  /^(claude|chatgpt|codex|gpt-(?!oss)|(sonnet|opus|haiku)(?![a-z])|o[134](?![a-z0-9]))/i;

const SIGN_IN_BARRED = "Its own sign-in can be a subscription's, which this eval never runs on.";

/** Who pays for the person's own Claude Code or Codex, as it is signed in. */
export function cliPays(cli: CliName, status: Status): string {
  const { billing } = status.clis[cli];
  if (billing === 'api_key') return `the API key that ${CLI_NAMES[cli]} is signed in with`;
  return billing === 'plan' ? PLANS[cli] : `${PLANS[cli]}, if that is how it is signed in`;
}

/** Who pays when Claude Code is started for the person, as a sentence. A key costs money, and a plan doesn't. */
export function claudeUses(status: Outcome<Status> | null): string {
  if (!status?.ok || status.value.clis.claude.billing === null)
    return `Uses ${PLANS.claude}, if that is how it is signed in. An API key costs money.`;
  const pays = cliPays('claude', status.value);
  return `Uses ${pays}${status.value.clis.claude.billing === 'api_key' ? ', which costs money' : ''}.`;
}

function cliProblem(cli: CliName, status: Status): string | null {
  const seen = status.clis[cli];
  if (!seen.found) return `${CLI_NAMES[cli]} isn't installed.`;
  return seen.signedIn === false ? `${CLI_NAMES[cli]} isn't signed in.` : null;
}

const modelOf = (name: string): string => name.slice(name.indexOf('/') + 1);

/** "newest Sonnet" for `sonnet`, as Claude Code has a new model under the old name once there is one. */
const claudeName = (model: string): string =>
  CLAUDE_NAMES.some((n) => n === model)
    ? `newest ${model.charAt(0).toUpperCase()}${model.slice(1)}`
    : model;

/** Which model Claude Code is started on, where the agent or gg-eval names one. */
export function claudeOn(model: string | null): string {
  const name = claudeName(model ?? CLAUDE_NAMES[0]);
  return name.startsWith('newest ') ? `the ${name}` : name;
}

/** The model without its provider, or the server it is on. */
const shortName = (name: string): string => {
  if (cliOf(name) === 'claude') return claudeName(modelOf(name));
  return name.startsWith('openai-api/')
    ? modelOf(name).replace(/^(local-\d+|my-[a-z0-9-]+)\//, '')
    : modelOf(name);
};

/** The server added in the app that a model is on. */
const addedServer = (name: string, status: Status): OtherServer | undefined =>
  status.added?.servers.find((s) => name.startsWith(`openai-api/${s.id}/`));

/** Its address, short enough for a line. */
export const hostOf = (address: string): string => new URL(address).host;

const serverPays = (server: OtherServer): string =>
  server.here ? `${server.name}, on this computer` : `${server.name}, at ${hostOf(server.address)}`;

/** Whether there is any model to use, of whatever kind. */
export const connectedAny = (status: Status): boolean =>
  usableClis(status.clis).length > 0 ||
  status.keys.some((k) => k.set) ||
  status.local.some((s) => s.problem === null && s.models.length > 0) ||
  (status.added?.servers.some((s) => s.problem === null) ?? false);

const serverOf = (name: string, status: Status) =>
  status.local.find((s) => s.models.some((m) => m === name || m === `${name}:latest`));

const isLocalName = (name: string): boolean => /^(ollama|openai-api\/local-\d+)\//.test(name);

const CAN_BE_A_PLAN = "a token that can be a Claude plan's";

/** Why a provider's key can't be used, or null when it can. */
const keyProblem = (key: KeyProvider): string | null =>
  key.set ? null : (key.problem ?? `${key.variable} isn't set.`);

/** Who pays with a provider's key, or with what is set in its place. */
export function keyPays(key: KeyProvider): string {
  if (key.payer === 'plan') return `${CAN_BE_A_PLAN} (${key.variable})`;
  if (key.payer === 'elsewhere') return `a server other than ${key.title}'s own`;
  return `your ${key.title} API key`;
}

/** A named model as its row says it. Without a status, only its name is known. */
function named(name: string, status: Status | null): ModelRow {
  const row = { ...EMPTY, name: shortName(name) };
  if (status === null) return row;
  const cli = cliOf(name);
  if (cli !== null) return { ...row, pays: cliPays(cli, status), problem: cliProblem(cli, status) };
  if (isLocalName(name)) return { ...row, ...local(name, status) };
  const server = addedServer(name, status);
  if (server) return { ...row, pays: serverPays(server), problem: server.problem };
  const [prefix = '', service = '', deeper] = name.split('/');
  if (deeper !== undefined && CLOUDS.includes(service))
    return { ...row, pays: `your account with ${service}` };
  if (RUNS_HERE.includes(prefix)) return { ...row, pays: 'this computer or a server of your own' };
  const broken = status.added?.keys.find((k) => k.provider === prefix)?.problem;
  if (broken) return { ...row, problem: broken };
  const provider = status.keys.find((k) => k.provider === prefix);
  if (provider === undefined) {
    const paid = prefix.startsWith('openai-api') ? service : prefix;
    return { ...row, pays: `your API key for ${paid}` };
  }
  // It can be signed in to another way, such as with Google Cloud's own sign-in.
  const note = keyProblem(provider);
  return { ...row, pays: keyPays(provider), note };
}

const EMPTY = { pays: null, problem: null, note: null };

function local(name: string, status: Status): Pick<ModelRow, 'pays' | 'problem'> {
  const server = serverOf(name, status);
  if (server?.problem === null) return { pays: HERE, problem: null };
  if (server) return { pays: 'another server', problem: null };
  // As Ollama names the models that it runs for the person in its own cloud.
  if (/^ollama\/.*[:-]cloud$/.test(name))
    return { pays: "your Ollama account, on Ollama's own servers", problem: null };
  // A port that isn't looked at can have a server all the same, and the engine asks it before the run.
  if (!name.startsWith('ollama/')) return { pays: HERE, problem: null };
  const running = status.local.some((s) => s.name === 'Ollama');
  return {
    pays: HERE,
    problem: running
      ? `Ollama doesn't have ${modelOf(name)} on this computer.`
      : "Ollama isn't running.",
  };
}

/** The grader the engine picks when none is named: the first of Claude Code and Codex that can be used. */
export function defaultGrader(status: Status | null): string | null {
  const first = status === null ? undefined : usableClis(status.clis)[0];
  return first === undefined ? null : DEFAULT_GRADERS[first];
}

/**
 * The grader to use where the person chose none: empty for the engine's own choice. An eval that could look adversarial
 * needs one named, and has the published one when API keys are allowed.
 */
export const graderOr = (chosen: string, published: string | null, on: RunOn | null): string =>
  chosen || (on === 'api-key' ? (published ?? '') : '');

/**
 * The model that a role has, with an empty name for the engine's own choice of grader. One that the person didn't choose
 * is held back when its key isn't set, and one that they did is the engine's to judge.
 */
export function modelRow(
  role: Role,
  name: string,
  status: Status | null,
  chosen = true,
  on: RunOn | null = null,
): ModelRow {
  const model = name.trim();
  if (role === 'grader' && model === '' && on !== null)
    return { ...EMPTY, name: 'No grader yet', problem: 'Choose one.' };
  if (role === 'grader' && model === '') {
    const picked = defaultGrader(status);
    if (picked !== null) return named(picked, status);
    if (status === null) return { ...EMPTY, name: 'Claude Code or Codex' };
    return {
      ...EMPTY,
      name: 'No grader yet',
      problem: connectedAny(status)
        ? 'Claude Code or Codex grades unless you choose, and neither is set up here. Choose one.'
        : 'No model is connected yet.',
    };
  }
  const wrong = role === 'grader' ? graderModelProblem(model) : customerModelProblem(model);
  if (wrong !== null) return { ...EMPTY, name: model || 'No model yet', problem: wrong };
  const row = named(model, status);
  const cli = cliOf(model);
  const cant = cli && cantPlay(role, cli);
  if (cant) return { ...row, problem: cant, note: null };
  const kept = status === null ? null : barred(model, status, on);
  if (kept !== null) return { ...row, problem: kept, note: null };
  return chosen ? row : { ...row, problem: row.problem ?? row.note, note: null };
}

/** What a Claude Code agent runs on: its sign-in until the person chooses, and only an API key where that can't be. */
export const agentOnOr = (chosen: AgentOn | undefined, on: RunOn | null): AgentOn =>
  on === null ? (chosen ?? 'sign-in') : 'api-key';

const CLAUDE_CODE_NOT_HERE = "Claude Code can't use a model on this computer. Choose API key.";

const KEY_FROM = { app: 'added in this app', shell: 'from your shell', dotenv: 'from a .env file' };

/**
 * The model of the agent under test, which only a Claude Code agent has gg-eval choose the payer of. `chosen` is the
 * person's choice for one that names none.
 */
export function agentRow(
  agent: { type: string; model: string | null },
  on: AgentOn | null,
  status: Status | null,
  runOn: RunOn | null = null,
  chosen: string | null = null,
): ModelRow {
  if (agent.type !== 'claude-code') return { ...EMPTY, name: 'Chosen in its own code' };
  const name = claudeName(agent.model ?? chosen ?? CLAUDE_NAMES[0]);
  if (status === null) return { ...EMPTY, name };
  const kept = runOn === 'local' ? CLAUDE_CODE_NOT_HERE : null;
  if (on !== 'api-key')
    return {
      ...EMPTY,
      name,
      pays: cliPays('claude', status),
      problem: kept ?? cliProblem('claude', status),
    };
  const { found } = status.clis.claude;
  return {
    ...EMPTY,
    name,
    pays: `your Anthropic API key${status.agentKeyFrom ? `, ${KEY_FROM[status.agentKeyFrom]}` : ''}`,
    problem: kept ?? (found ? status.agentKeyProblem : "Claude Code isn't installed."),
  };
}

/** What a Claude Code agent can run on, for its picker. */
export function agentChoices(status: Status, runOn: RunOn | null = null): ModelChoice[] {
  const choice = { recommended: false, fix: null };
  return [
    {
      ...choice,
      value: 'sign-in',
      name: "Claude Code's own sign-in",
      about: `on ${cliPays('claude', status)}`,
      problem: runOn === null ? cliProblem('claude', status) : SIGN_IN_BARRED,
      fix: runOn === null ? { setUp: 'Set up Claude Code' } : { instead: 'Choose an API key.' },
    },
    {
      ...choice,
      value: 'api-key',
      name: 'Your Anthropic API key',
      about: `${status.agentKeyFrom ? `${KEY_FROM[status.agentKeyFrom]}, ` : ''}billed for each token`,
      problem: runOn === 'local' ? CLAUDE_CODE_NOT_HERE : status.agentKeyProblem,
      fix: runOn === 'local' ? null : { setUp: 'Add a key' },
    },
    {
      ...choice,
      value: 'local',
      name: 'A model on this computer',
      about: '',
      problem: "Anthropic doesn't support Claude Code with other companies' models.",
      fix: { instead: 'Choose its own sign-in or an API key.' },
    },
  ];
}

/** The models of a Claude Code agent that names none. A model's full name is the same with an API key. */
export function agentModels(lists: ModelLists | null): ModelChoice[] {
  const choice = { problem: null, fix: null, recommended: false };
  const exact = (lists?.keys.anthropic ?? []).map(modelOf);
  return [
    ...CLAUDE_NAMES.map((name, i) => ({
      ...choice,
      value: name,
      name: claudeName(name),
      about: i === 0 ? 'used unless you choose' : '',
    })),
    ...exact.map((name) => ({ ...choice, value: name, name, about: '', extra: true as const })),
  ];
}

/** How many of a provider's models are shown before the person searches. */
const SHOWN = 4;
/** How many a search shows in each group. */
const MOST_FOUND = 30;

const cut = (choices: ModelChoice[]): ModelChoice[] =>
  choices.map((c, i) => (i < SHOWN ? c : { ...c, extra: true }));

/** What the picker shows: a few of each provider's until the person searches, and then all that has every word. */
export function shownGroups(groups: ModelGroup[], search: string, selected: string): ModelGroup[] {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0)
    return groups.map((g) => ({
      ...g,
      choices: g.choices.filter((c) => !c.extra || c.value === selected),
    }));
  return groups
    .map((g) => ({
      ...g,
      choices: g.choices
        .filter((c) => {
          const said = `${c.value} ${c.name}`.toLowerCase();
          return words.every((word) => said.includes(word));
        })
        .slice(0, MOST_FOUND),
    }))
    .filter((g) => g.choices.length > 0);
}

/**
 * What Enter picks for the text in the search, or null. Part of a name can look like a whole one, so while it finds
 * others, only a name that is there is taken, or the one match for a text that can't be a name.
 */
export function entered(typed: string, isName: boolean, found: ModelChoice[]): string | null {
  const usable = found.filter((c) => c.problem === null && !needsName(c.value));
  if (usable.some((c) => c.value === typed)) return typed;
  if (isName) return found.length === 0 ? typed : null;
  return found.length === 1 ? (usable[0]?.value ?? null) : null;
}

/** That the models shown may not be the newest, and why, or null. `lists` is null until they are asked for. */
export function listsNote(
  lists: Outcome<ModelLists> | null,
  asking: boolean,
  status: Status,
): string | null {
  if (asking) return 'Asking for the newest models…';
  if (lists === null) return null;
  const known = 'so these are the ones that gg-eval knows';
  if (!lists.ok) return `Couldn't ask for the newest models, ${known}.`;
  const failed = status.keys.filter((k) => lists.value.failed.includes(k.provider));
  if (failed.length === 0) return null;
  return `Couldn't read the list of models from ${failed.map((k) => k.title).join(', ')}, ${known}.`;
}

/**
 * Everything a role can be given, in groups by who pays, with what can't be used now and why. With `lists`, the models
 * that there are now, and without, those that gg-eval knows.
 */
export function modelGroups(
  role: Role,
  published: string | null,
  status: Status,
  on: RunOn | null = null,
  lists: ModelLists | null = null,
): ModelGroup[] {
  const choice = (
    name: string,
    about: string,
    problem: string | null,
    fix: ModelChoice['fix'] = null,
  ): ModelChoice => {
    const kept = barred(name, status, on);
    const instead =
      on === 'local'
        ? 'Choose one on this computer, or run it on an API key.'
        : 'Choose one on an API key or on this computer.';
    return {
      value: name,
      name: shortName(name),
      about,
      problem: kept ?? problem,
      fix: kept !== null ? { instead } : problem === null ? null : fix,
      recommended: name === published,
    };
  };
  const cli = (c: CliName): ModelChoice[] => {
    const cant = cantPlay(role, c);
    const problem = cant ?? cliProblem(c, status);
    const unless = on === null && role === 'grader' ? defaultGrader(status) : null;
    const own = (name: string): ModelChoice => ({
      ...choice(
        name,
        `${name === unless ? 'used unless you choose, ' : ''}on ${cliPays(c, status)}${role === 'grader' ? '' : ', asked many times in each task'}`,
        problem,
        cant !== null
          ? { instead: 'Choose one on an API key or on this computer.' }
          : { setUp: `Set up ${CLI_NAMES[c]}` },
      ),
      name: `${CLI_NAMES[c]}, ${shortName(name)}`,
    });
    const first = own(DEFAULT_GRADERS[c]);
    // Any other of its models would say the same.
    if (first.problem !== null) return [first];
    const names = c === 'claude' ? CLAUDE_NAMES.map((n) => `claude-code/${n}`) : [];
    const others = (lists?.clis[c] ?? names).filter((n) => n !== DEFAULT_GRADERS[c]);
    return [first, ...cut(others.map(own))];
  };
  const byKey = CLIS.filter((c) => status.clis[c].billing === 'api_key');
  const byPlan = CLIS.filter((c) => !byKey.includes(c));

  const namesOf = (k: KeyProvider): string[] => {
    const now = k.payer === 'api_key' ? lists?.keys[k.provider] : undefined;
    if (!now) return k.models;
    // The one that the person saved with the key, which the list may not have, such as a deployment of their own.
    const own = status.added?.keys.find((a) => a.provider === k.provider)?.model ?? null;
    return own === null ? now : [own, ...now.filter((m) => m !== own)];
  };
  const models = status.keys.flatMap((k) =>
    k.set
      ? namesOf(k).length === 0
        ? // Whose models gg-eval doesn't know. Picking it starts the name to type.
          [
            {
              value: `${k.provider}/`,
              name: k.title,
              about: `on ${keyPays(k)}. Name one of its models.`,
              problem: null,
              fix: null,
              recommended: false,
            },
          ]
        : cut(
            namesOf(k)
              .filter((m) => m !== published)
              .map((m) => choice(m, `on ${keyPays(k)}`, null)),
          )
      : // One row for a provider without a key, as any of its models would say the same.
        published?.startsWith(`${k.provider}/`)
        ? []
        : [
            {
              value: `${k.provider}/`,
              name: k.title,
              about: '',
              problem: keyProblem(k),
              fix: { setUp: 'Add a key' },
              recommended: false,
            },
          ],
  );
  const first = published === null ? null : named(published, status);
  if (published !== null && first !== null)
    models.unshift(
      choice(
        published,
        `in the published results, on ${first.pays ?? 'your API key'}`,
        first.problem ?? first.note,
        { setUp: 'Add a key' },
      ),
    );

  const here = status.local.flatMap((s) =>
    s.models.map((m) => choice(m, `in ${s.name}, at ${s.address}`, s.problem)),
  );
  const servers = (onThis: boolean) =>
    (status.added?.servers ?? [])
      .filter((s) => s.here === onThis)
      .map((s) => choice(s.model, `on ${serverPays(s)}`, s.problem));
  const locked = status.local.filter((s) => s.needsKey);
  const groups: ModelGroup[] = [
    { title: 'Your subscription', choices: byPlan.flatMap(cli), empty: null },
    { title: 'API key', choices: [...byKey.flatMap(cli), ...models], empty: null },
    { title: 'Other servers', choices: servers(false), empty: null },
    {
      title: 'This computer',
      choices: [...here, ...servers(true)],
      empty:
        locked.length > 0
          ? `${locked.map((s) => s.name).join(' and ')} is running, but wants its API key. Add it under Connect a model, Local model.`
          : 'No program with a model, such as Ollama or LM Studio, was found running.',
    },
  ];
  return groups.filter((g) => g.choices.length > 0 || g.empty !== null);
}

/** Whether a choice is a provider alone, whose model has to be typed. */
export const needsName = (value: string): boolean => value.endsWith('/');

/** What is connected that a role can be given, with a provider alone where its models aren't known. */
export const usableChoices = (
  role: Role,
  published: string | null,
  status: Status,
  on: RunOn | null = null,
): ModelChoice[] =>
  modelGroups(role, published, status, on)
    .flatMap((g) => g.choices)
    .filter(
      (c) =>
        c.problem === null &&
        // The published one is listed even where the app can't tell if there is a key for it.
        (!c.recommended ||
          status.keys.some((k) => k.set && c.value.startsWith(`${k.provider}/`)) ||
          connectedName(c.value, status)),
    );

/**
 * What to offer in one click where a role has no model that can be used: the published one if it can be, or else the
 * first that is connected. Null when there is none. It is only ever used once the person picks it.
 */
export const firstChoice = (...of: Parameters<typeof usableChoices>): ModelChoice | null =>
  usableChoices(...of).find((c) => !needsName(c.value)) ?? null;

/** The model that reads an agent to suggest evals. */
export interface Reader {
  /** Null for the engine's own choice, which is the first of Claude Code and Codex that can be used. */
  model: string | null;
  name: string;
  /** Which of its models, for Claude Code or Codex. */
  on: string | null;
  /** Who pays, as a sentence. */
  uses: string;
}

/** The model that each reads on, as the engine has it when none is named. */
const READS: Record<CliName, string> = {
  claude: `claude-code/${CLAUDE_NAMES[0]}`,
  codex: DEFAULT_GRADERS.codex,
};

/** Who would read an agent now, or null while nothing that can is connected. */
export function readerOf(status: Outcome<Status> | null): Reader | null {
  if (!status?.ok)
    return readyFrom(status) === null
      ? {
          model: null,
          name: 'your Claude Code or Codex',
          on: null,
          uses: 'Uses your Claude or ChatGPT plan.',
        }
      : null;
  const [cli] = usableClis(status.value.clis);
  if (cli !== undefined)
    return {
      // Named, as the engine could pick the other one by the time it's asked.
      model: READS[cli],
      name: `your ${CLI_NAMES[cli]}`,
      on: cli === 'claude' ? claudeOn(null) : shortName(READS[cli]),
      uses: `Uses ${cliPays(cli, status.value)}.`,
    };
  const first = firstChoice('grader', null, status.value);
  if (first === null) return null;
  const pays = named(first.value, status.value).pays ?? 'the model you connected';
  return {
    model: first.value,
    name: first.name,
    on: null,
    uses: pays === HERE ? `Runs on ${HERE}.` : `Uses ${pays}.`,
  };
}

const connectedName = (name: string, status: Status): boolean =>
  serverOf(name, status) !== undefined || addedServer(name, status) !== undefined;

/** Who paid for a part of a finished run, in words that follow its model's name. */
export function paidWords(payer: Payer | null, model: string | null): string | null {
  if (payer === null) return null;
  const cli = model === null ? 'claude' : cliOf(model);
  if (payer === 'plan') return `on ${cli === null ? CAN_BE_A_PLAN : PLANS[cli]}`;
  if (payer === 'local') return 'on this computer';
  if (payer === 'elsewhere') return 'on another server';
  return model !== null && cli !== null
    ? `on the API key that ${cliNames([cli])} was signed in with`
    : 'on an API key';
}
