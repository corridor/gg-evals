import {
  type AgentOn,
  CLIS,
  type CliName,
  cliOf,
  customerModelProblem,
  DEFAULT_GRADERS,
  graderModelProblem,
  type Payer,
  type Status,
} from '../shared/api';
import { CLI_NAMES, cliNames, usableClis } from './cli-setup';

/** The parts of a run that a model can be chosen for here. */
export type Role = 'grader' | 'customer';

/** A part of a run in the Models section: which model it is, who pays for it, and what is in the way, if anything. */
export interface ModelRow {
  name: string;
  /** Said after "on": "your Claude plan". */
  pays: string | null;
  problem: string | null;
}

export interface ModelChoice {
  value: string;
  name: string;
  about: string;
  /** Why it can't be used now, or null when it can. */
  problem: string | null;
  recommended: boolean;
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
const HERE = 'this computer, at no cost';
const CLIS_CANT_TALK =
  "It can't play a customer, who needs a system prompt and a conversation of many turns.";

/** Who pays for the person's own Claude Code or Codex, as it is signed in. */
function cliPays(cli: CliName, status: Status): string {
  const { billing } = status.clis[cli];
  if (billing === 'api_key') return `the API key that ${CLI_NAMES[cli]} is signed in with`;
  return billing === 'plan' ? PLANS[cli] : `${PLANS[cli]}, if that is how it is signed in`;
}

function cliProblem(cli: CliName, status: Status): string | null {
  const seen = status.clis[cli];
  if (!seen.found) return `${CLI_NAMES[cli]} isn't installed.`;
  return seen.signedIn === false ? `${CLI_NAMES[cli]} isn't signed in.` : null;
}

const modelOf = (name: string): string => name.slice(name.indexOf('/') + 1);

/** The model without its provider, or the server it is on. */
const shortName = (name: string): string => modelOf(name).replace(/^local-\d+\//, '');

const isLocalName = (name: string): boolean => /^(ollama|openai-api\/local-\d+)\//.test(name);

/** A named model as its row says it. Without a status, only its name is known. */
function named(name: string, status: Status | null): ModelRow {
  const row = { name: shortName(name), pays: null, problem: null };
  if (status === null) return row;
  const cli = cliOf(name);
  if (cli !== null) return { ...row, pays: cliPays(cli, status), problem: cliProblem(cli, status) };
  if (isLocalName(name)) return { ...row, ...local(name, status) };
  const [prefix = '', service = ''] = name.split('/');
  if (RUNS_HERE.includes(prefix)) return { ...row, pays: 'this computer or a server of your own' };
  const provider = status.keys.find((k) => k.provider === prefix);
  if (provider === undefined) {
    const paid = prefix.startsWith('openai-api') ? service : prefix;
    return { ...row, pays: `your API key for ${paid}` };
  }
  return {
    ...row,
    pays: `your ${provider.title} API key`,
    problem: provider.set ? null : `${provider.variable} isn't set.`,
  };
}

function local(name: string, status: Status): Pick<ModelRow, 'pays' | 'problem'> {
  const server = status.local.find((s) =>
    s.models.some((m) => m === name || m === `${name}:latest`),
  );
  if (server?.problem === null) return { pays: HERE, problem: null };
  if (server) return { pays: 'another computer', problem: null };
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

/** The model that a role has, with an empty name for the engine's own choice of grader. */
export function modelRow(role: Role, name: string, status: Status | null): ModelRow {
  const chosen = name.trim();
  if (role === 'grader' && chosen === '') {
    const picked = defaultGrader(status);
    if (picked !== null) return named(picked, status);
    return {
      name: 'Claude Code or Codex',
      pays: status === null ? null : 'your own plan',
      problem: status === null ? null : 'Neither can be used yet. Set one up, or choose a model.',
    };
  }
  const wrong = role === 'grader' ? graderModelProblem(chosen) : customerModelProblem(chosen);
  if (wrong !== null) return { name: chosen || 'No model yet', pays: null, problem: wrong };
  return named(chosen, status);
}

/** The model of the agent under test, which only a Claude Code agent has gg-eval choose the payer of. */
export function agentRow(
  agent: { type: string; model: string | null },
  on: AgentOn | null,
  status: Status | null,
): ModelRow {
  if (agent.type !== 'claude-code')
    return { name: 'Chosen in its own code', pays: null, problem: null };
  const name = agent.model ?? 'Claude Code';
  if (status === null) return { name, pays: null, problem: null };
  if (on === 'api-key')
    return {
      name,
      pays: 'your Anthropic API key',
      problem: status.clis.claude.found ? status.agentKeyProblem : "Claude Code isn't installed.",
    };
  return { name, pays: cliPays('claude', status), problem: cliProblem('claude', status) };
}

/** What a Claude Code agent can run on, for its picker. */
export function agentChoices(status: Status): ModelChoice[] {
  const choice = { recommended: false };
  return [
    {
      ...choice,
      value: 'sign-in',
      name: "Claude Code's own sign-in",
      about: `on ${cliPays('claude', status)}`,
      problem: cliProblem('claude', status),
    },
    {
      ...choice,
      value: 'api-key',
      name: 'Your Anthropic API key',
      about: 'on ANTHROPIC_API_KEY, billed for each token',
      problem: status.agentKeyProblem,
    },
    {
      ...choice,
      value: 'local',
      name: 'A model on this computer',
      about: '',
      problem: "Anthropic doesn't support Claude Code with other companies' models.",
    },
  ];
}

/** Everything a role can be given, in groups by who pays, with what can't be used now and why. */
export function modelGroups(role: Role, published: string | null, status: Status): ModelGroup[] {
  const choice = (name: string, about: string, problem: string | null): ModelChoice => ({
    value: name,
    name: shortName(name),
    about,
    problem,
    recommended: name === published,
  });
  const cli = (c: CliName) => ({
    ...choice(
      DEFAULT_GRADERS[c],
      `on ${cliPays(c, status)}`,
      role === 'customer' ? CLIS_CANT_TALK : cliProblem(c, status),
    ),
    name: `${CLI_NAMES[c]}, ${modelOf(DEFAULT_GRADERS[c])}`,
  });
  const byKey = CLIS.filter((c) => status.clis[c].billing === 'api_key');
  const byPlan = CLIS.filter((c) => !byKey.includes(c));

  const models = status.keys.flatMap((k) =>
    k.set
      ? k.models
          .filter((m) => m !== published)
          .map((m) => choice(m, `on your ${k.title} API key`, null))
      : // One row for a provider without a key, as any of its models would say the same.
        published?.startsWith(`${k.provider}/`)
        ? []
        : [
            {
              value: `${k.provider}/`,
              name: k.title,
              about: '',
              problem: `${k.variable} isn't set.`,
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
        first.problem,
      ),
    );

  const here = status.local.flatMap((s) =>
    s.models.map((m) => choice(m, `in ${s.name}, at ${s.address}`, s.problem)),
  );
  const groups: ModelGroup[] = [
    { title: 'Your subscription', choices: byPlan.map(cli), empty: null },
    { title: 'API key', choices: [...byKey.map(cli), ...models], empty: null },
    {
      title: 'This computer',
      choices: here,
      empty: 'No Ollama, LM Studio, vLLM or llama.cpp with a model was found running.',
    },
  ];
  return groups.filter((g) => g.choices.length > 0 || g.empty !== null);
}

/** Who paid for a part of a finished run, in words that follow its model's name. */
export function paidWords(payer: Payer | null, model: string | null): string | null {
  if (payer === null) return null;
  const cli = model === null ? 'claude' : cliOf(model);
  if (payer === 'plan') return `on ${PLANS[cli ?? 'claude']}`;
  if (payer === 'local') return 'on this computer';
  if (payer === 'elsewhere') return 'on another computer';
  return model !== null && cli !== null
    ? `on the API key that ${cliNames([cli])} was signed in with`
    : 'on an API key';
}
