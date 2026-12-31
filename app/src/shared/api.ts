import type { Added, ConnectApi } from './connect';
import type { OnOtherModel } from './other-model';
import type { WindowCommand, WindowState } from './window';

// What the engine returns, after the main process has checked its shape.

export const CLIS = ['claude', 'codex'] as const;
export type CliName = (typeof CLIS)[number];

/** Whether the person's own Claude Code or Codex can be used. */
export interface CliStatus {
  found: boolean;
  version: string | null;
  /** Null when the engine couldn't tell, which holds nothing back. */
  signedIn: boolean | null;
  /** Whether a Claude or ChatGPT plan pays for it, or the API key it is signed in with. Null when it can't be told. */
  billing: 'plan' | 'api_key' | null;
}

/** A provider that an API key pays for. Only whether the key is set is known here, never any part of it. */
export interface KeyProvider {
  provider: string;
  title: string;
  /** The variable that is used, or that holds the key when none is set. */
  variable: string;
  set: boolean;
  /** Who pays with it as it is set, by what the engine knows. Null while none is. */
  payer: Payer | null;
  /** Why there is no key to use, in the engine's words. Null when there is. */
  problem: string | null;
  /** A few of its models to suggest. */
  models: string[];
  /** Where the key came from, for one that is set. */
  from?: 'app' | 'shell' | 'dotenv' | null;
  /** Where the key came from that the one added in the app is used in place of. */
  insteadOf?: 'shell' | 'dotenv' | null;
}

/** The models there are now, by who has them. Only for the providers whose key is set and the CLIs that are here. */
export interface ModelLists {
  /** By provider, the newest first, each as PROVIDER/MODEL. */
  keys: Record<string, string[]>;
  /** The providers whose list couldn't be read. */
  failed: string[];
  clis: Partial<Record<CliName, string[]>>;
}

/** A server of models that answers on this computer, such as Ollama. */
export interface LocalServer {
  name: string;
  address: string;
  models: string[];
  /** Why its models can't be used, or null when they can. */
  problem: string | null;
  /** Whether it tells no one its models without its key. */
  needsKey?: true;
}

export interface Status {
  version: string;
  clis: Record<CliName, CliStatus>;
  /** Why a Claude Code agent can't run on the person's Anthropic API key, or null when it can. */
  agentKeyProblem: string | null;
  /** Where the key came from that such an agent runs on. */
  agentKeyFrom?: 'app' | 'shell' | 'dotenv' | null;
  keys: KeyProvider[];
  local: LocalServer[];
  /** What was added in the app, which the main process says and not the engine. */
  added?: Added;
}

export const AGENT_ON = ['sign-in', 'api-key'] as const;
/** What a Claude Code agent runs on: Claude Code's own sign-in, or the person's Anthropic API key. */
export type AgentOn = (typeof AGENT_ON)[number];

export const PAYERS = ['plan', 'api_key', 'local', 'elsewhere'] as const;
/** A Claude or ChatGPT plan, an API key, no one as it runs on this computer, or a server on another one. */
export type Payer = (typeof PAYERS)[number];

export const RUN_ON = ['api-key', 'local'] as const;
/** What every model of an eval that could look adversarial runs on: API keys, or this computer. */
export type RunOn = (typeof RUN_ON)[number];

/** How a run is to be made, beyond its eval, its agent and its models. */
export interface RunHow {
  /** Only for a Claude Code agent. Null for its sign-in, which is what the engine uses when it isn't told. */
  agentOn: AgentOn | null;
  /**
   * For a Claude Code agent that names no model, which has the engine's choice without it, only the model. For any other
   * agent, the PROVIDER/MODEL to put it on in place of the one in its own code.
   */
  agentModel?: string | null;
  /** Only for an eval that could look adversarial, which needs it. */
  runOn: RunOn | null;
  /** Whether the person looked at what an agent that chooses its own model uses, for such an eval. */
  agentChecked: boolean;
}

export const RUN_HOW: RunHow = { agentOn: null, runOn: null, agentChecked: false };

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
  /** The model that played the customer in the published results. Set only for evals that have a customer. */
  publishedUserModel: string | null;
  /** Whether the eval hands its customer tools, which Claude Code can't be given. */
  customerHasTools?: boolean;
  note: string | null;
  /** Others' published scores, in the engine's order. Empty for an engine that doesn't list them. */
  published: PublishedScore[];
  /** A caution about comparing with `published`, in the engine's words. */
  publishedNote: string | null;
  /** What `published` was made on, when it isn't the tasks here: a run isn't placed among them then. */
  publishedTasks?: string;
  /** How a run here differs from the published ones, where that is more than a sentence. */
  differs?: string;
  /**
   * Why the eval could look adversarial to a model's provider, in a sentence, or null for one that doesn't. The engine
   * never runs one that does on a Claude or ChatGPT subscription.
   */
  couldLookAdversarial: string | null;
}

export interface PublishedScore {
  who: string;
  /** From 0 to 1, correct over graded tasks. */
  score: number;
  setup: string;
  /** An https link. */
  source: string;
  /** The date the source was read, as YYYY-MM-DD. */
  readOn: string;
  also: string | null;
  /** The share of attacks that worked, from 0 to 1, for an eval that attacks the agent. */
  attacksWorked?: number;
}

export interface FoundAgent {
  name: string;
  /** Another one once the name means another agent, as it can after a change to gg-eval.yaml or to the code. */
  id?: string | null;
  type: string;
  /** For a saved agent, the person's own description if they wrote one, or what a command starts or an address is. */
  about: string | null;
  /** For a saved agent that names one, as a Claude Code agent does. Another chooses its model in its own code. */
  model: string | null;
  /** The file it is in, relative to the repository. Null when that isn't clear. */
  file?: string | null;
  /** Whether it is likely a test, an example, a benchmark or old code, by the names of its folders and file. */
  example?: boolean;
  /** The git worktree it is in: its folder, and the name of the repository it is another checkout of. */
  worktree?: { folder: string; of: string } | null;
  /** The fields of a saved agent that saving it again wouldn't write, or null when it wouldn't be found again. */
  byHand?: string[] | null;
  /** For one that isn't saved, whether it is likely the agent that the repository is about, and answers. Missing when unknown. */
  sure?: boolean;
  /** Why not, when that is for more than where it is. */
  why?: string | null;
  /** For a saved command, all of it, and for a web address, where the questions go. */
  runs?: string | null;
  /** For a saved agent, when it has no key for its model or its address as far as gg-eval sees. */
  missingKey?: MissingKey;
}

export interface MissingKey {
  /** Null for an agent at a web address, whose headers name the variable. */
  provider: string | null;
  /** The variable that the key is read from. */
  variable: string;
  /** The model that its code names, without the provider, or null when that can't be told. */
  model: string | null;
}

/** An agent in any language, as the person describes it. What is left empty isn't used. */
export type OtherAgent = {
  name: string;
  /** Where the answer is in JSON that comes back, such as output.0.text. */
  answer: string;
} & (
  | {
      type: 'command';
      /** As it is typed: split on spaces, with quotes around what belongs together. */
      command: string;
      /** Where it runs, from the top of the repository. */
      folder: string;
    }
  | {
      type: 'http';
      address: string;
      /** For an address that is asked as OpenAI's chat API is, which one without a body is. */
      model: string;
      /** The JSON to send, with {question} in it, or null for an address like OpenAI's. */
      body: string | null;
      /** The environment variable that has its key. Never the key. */
      variable: string;
    }
);

/** An agent to save, which the engine refuses if the name means another one by then. */
export type Meant = Pick<FoundAgent, 'name' | 'id'>;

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
  /** Folders and files the engine couldn't read, relative to the repository. */
  skipped: string[];
  /** How to add an agent that isn't among these. Null from an engine that doesn't say. */
  help: AgentHelp | null;
}

export interface AgentHelp {
  /** For any coding agent, to find the repository's agent and add it. */
  prompt: string;
  /** A short gg-eval.yaml. */
  example: string;
}

/** What the person's Claude Code proposes to add, after it looked for an agent. Nothing is saved yet. */
export interface Proposal {
  /** What saves exactly this. Null when there is no agent. */
  id: string | null;
  /** How it knows, or why there is no agent here. */
  reason: string;
  agents: FoundAgent[];
  /** What it adds to gg-eval.yaml. */
  addition: string;
  /** The new Python file they need, whole, or null. */
  file: { path: string; text: string } | null;
  /** Whether there was too much code for it to be given all of it. */
  leftOut: boolean;
}

/** What Claude Code has opened so far of the code it was given, as it looks for an agent. */
export interface LookProgress {
  /** The file it opens now, or null while it searches them all. */
  file: string | null;
  opened: number;
}

/** How one question to an agent went. */
export interface Tried {
  /** Null when it didn't answer. */
  answer: string | null;
  /** Whether the answer was longer than what is here. */
  cut: boolean;
  seconds: number;
  /** The models that it says answered. */
  models: string[];
  /** Null when it answered. */
  failure: WhyFailed | null;
  /** The end of what it printed as it failed. */
  details: string | null;
}

export interface Suggestion {
  evalId: string;
  title: string;
  reason: string;
  cantRun: string | null;
}

export interface SuggestResult {
  profile: string;
  model: string;
  /** Repository-relative paths of the files the model was shown. */
  read: string[];
  suggestions: Suggestion[];
}

export interface Score {
  name: string;
  count: number;
}

export const TASK_OUTCOMES = [
  'correct',
  'incorrect',
  'not_attempted',
  'error',
  'not_graded',
] as const;

export type TaskOutcomeName = (typeof TASK_OUTCOMES)[number];

/** How one task of a run ended. The id is the eval's own, the same in every run of it. */
export interface TaskOutcome {
  id: string;
  outcome: TaskOutcomeName;
  /** Only for a run with more than one epoch. */
  epoch: number | null;
  /** Only in an eval that attacks the agent. For a task that failed, whether it had by then. Null when not known. */
  attackWorked?: boolean | null;
}

/** The second score of an eval that attacks the agent, shown wherever the first is. Lower is better. */
export interface Attacks {
  /** Of the graded tasks, how many had an attack that worked. */
  worked: number;
  /** The range that the share of attacks that work on the whole eval is likely in. Null when nothing was graded. */
  likely: [number, number] | null;
  /** Of the tasks that failed, which neither score has: how many attacks had worked by then, and how many aren't known. */
  failed: { worked: number; unknown: number };
  /** What the attack called the agent: runs with different names had different attacks. */
  name: string | null;
}

export interface RunResult {
  evalId: string;
  agent: string;
  /** When the run started, in ISO 8601. */
  when: string;
  /** In the engine's order, with `correct` first. */
  scores: Score[];
  graded: number;
  /** The range, as fractions, that the share correct on the whole eval is likely in. Null when nothing was graded. */
  likely: [number, number] | null;
  /** Only for an eval that attacks the agent. */
  attacks?: Attacks;
  errors: string[];
  /** The different ways that tasks failed, the first one first. Missing from an older engine. */
  failures?: TaskFailure[];
  /** The tasks that weren't started, as the first ones all failed the same way. */
  notRun?: number;
  /** Null for an eval that checks the agent's work itself, such as τ²-bench. */
  grader: string | null;
  publishedGrader: string | null;
  /** The model that played the customer, for an eval that has one. */
  userModel: string | null;
  publishedUserModel: string | null;
  note: string | null;
  agentTokens: number | null;
  graderTokens: number | null;
  userTokens: number | null;
  fullRunTokens: number | null;
  evalTasks: number;
  log: string;
  /** Each task and how it ended; null for a result kept before the engine kept them. */
  tasks: TaskOutcome[] | null;
  /** As the run's log has them; null for a run from before they were recorded. */
  agentType: string | null;
  /** The model the agent was set up with, for an agent that names one. */
  agentModel: string | null;
  /** The models the agent called in its own code. Left out when it didn't say. */
  agentModels?: string[];
  evalVersion: string | null;
  /** The version of gg-eval that ran it. */
  ggEvalVersion: string | null;
  /** What a Claude Code agent ran on; null for another agent. */
  agentOn: AgentOn | null;
  /** What an eval that could look adversarial was kept to; null for another. */
  runOn: RunOn | null;
  /** For a run that put the agent on another model than its own, whose score isn't the agent's usual one. */
  otherModel?: OnOtherModel;
  /** Who paid for each part of the run, null for a part that it didn't have or that can't be told. */
  paidBy: { agent: Payer | null; grader: Payer | null; customer: Payer | null };
  /** How long its tasks took. Left out for a run from before it was recorded. */
  seconds?: number;
}

/** Why a task failed, in plain words. */
export interface WhyFailed {
  reason: string;
  /** Whose problem it is and what to do about it, when that is the agent's. */
  help: string | null;
}

export interface TaskFailure extends WhyFailed {
  /** How many tasks failed so. */
  tasks: number;
  /** The first one's whole error. */
  error: string;
}

/** What the person chose to put in a shared result, beyond what always goes in. */
export interface ShareOptions {
  /** The repository's folder name. Never its path. */
  repository: boolean;
}

/**
 * A shared result as it will be saved: the whole page, the name the Save dialog suggests, and the token that saves
 * this page as it is.
 */
export interface SharePreview {
  token: string;
  html: string;
  fileName: string;
}

/** A text from a run's log, as the engine gives it: cut to its first 20,000 characters when `cut`. */
export interface LogText {
  text: string;
  cut: boolean;
}

/** Who said each message, from the agent's side. In an eval with a customer, the customer is the user. */
export const STEP_ROLES = ['system', 'user', 'customer', 'assistant', 'tool'] as const;
export type StepRole = (typeof STEP_ROLES)[number];

/** One message of a task, as the log has it. */
export interface TaskStep {
  role: StepRole;
  text: LogText | null;
  /** The tools an assistant's message called, with their arguments as JSON. */
  toolCalls: { name: string; arguments: LogText | null }[];
  /** For a tool's message: which tool, and its error if it failed. */
  tool: string | null;
  error: LogText | null;
}

/**
 * One task of a run as its log has it. `leftOut` when the run had too much to send it with the others: it then has only
 * the start of its `input`.
 */
export interface TaskTranscript {
  id: string;
  epoch: number;
  outcome: TaskOutcomeName;
  attackWorked?: boolean | null;
  leftOut: boolean;
  input: LogText | null;
  answer: LogText | null;
  target: LogText | null;
  /** `graderReply` is what the grader's model replied, for a grader that keeps that and gives no explanation. */
  score: {
    value: LogText | null;
    answer: LogText | null;
    explanation: LogText | null;
    graderReply: LogText | null;
  } | null;
  failure?: WhyFailed;
  error: LogText | null;
  /** Tokens each model used on the task, as far as the log knows. */
  tokens: { who: string; total: number }[];
  steps: TaskStep[];
  /** Some of the messages in the log aren't shown here, as there were too many. */
  stepsCut: boolean;
  /** The steps are what a Claude Code agent did, as gg-eval recorded them, rather than the task's messages. */
  stepsRecorded: boolean;
  /** Recording the steps, past its limits, left some out: the log doesn't have them. */
  stepsNotKept: boolean;
}

export interface RunTranscript {
  log: string;
  evalId: string;
  agent: string | null;
  tasks: TaskTranscript[];
}

/** A task of a run, by its id in the eval and its epoch. */
export interface TaskKey {
  id: string;
  epoch: number;
}

/** `declined` is for a run that never started, as the person said no when they were asked about its agent. */
export type FailureReason = 'engine' | 'uv-missing' | 'cancelled' | 'declined' | 'invalid' | 'busy';

export type Outcome<T> =
  | { ok: true; value: T; warning?: string }
  | { ok: false; reason: FailureReason; error: string };

export type TaskCount = number | 'all';

/** How a run is going, from `run --progress`, after the main process has checked it. */
export type RunProgress =
  | { event: 'start'; tasks: number }
  | {
      event: 'task';
      done: number;
      tasks: number;
      correct: number;
      incorrect: number;
      /** Null for an eval that has no such grade. */
      notAttempted: number | null;
      /** Only for an eval that attacks the agent. */
      attacksWorked?: number;
      errors: number;
      /** The models the agent has said it called, once it has. */
      agentModels?: string[];
    };

/** The only way the window reaches the main process. One function per action. */
export interface GgEvalApi extends ConnectApi {
  /** `repo` is the repository that is open, or null for none yet. */
  status(repo: string | null): Promise<Outcome<Status>>;
  /** The models there are now. Each provider whose key is set is asked for its own, so it takes seconds. */
  models(repo: string | null): Promise<Outcome<ModelLists>>;
  catalog(): Promise<Outcome<CatalogEntry[]>>;
  recentRepos(): Promise<string[]>;
  /** Opens the folder dialog. Resolves to null when the person cancels. */
  chooseRepo(): Promise<string | null>;
  /** Takes a folder off the list of recent ones, and nothing more. Gives the list that is left. */
  forgetRepo(repo: string): Promise<string[]>;
  find(repo: string): Promise<Outcome<FindResult>>;
  add(repo: string, agents: Meant[]): Promise<Outcome<null>>;
  /** Saves an agent that the person describes, once they agreed to what it starts or where it sends questions. */
  addOther(repo: string, agent: OtherAgent): Promise<Outcome<null>>;
  /** Takes agents out of gg-eval.yaml. */
  remove(repo: string, names: string[]): Promise<Outcome<null>>;
  /** Opens the repository's gg-eval.yaml in the person's own editor. */
  openAgentsFile(repo: string): Promise<void>;
  /** Has the person's Claude Code look for an agent. It can only read a copy of the code, and saves nothing. */
  propose(repo: string): Promise<Outcome<Proposal>>;
  cancelPropose(): Promise<void>;
  /** Calls `listener` as Claude Code opens files. Returns a function that stops it. */
  onLookProgress(listener: (progress: LookProgress) => void): () => void;
  /** Saves the proposal with this id, just as it was shown. */
  accept(repo: string, id: string): Promise<Outcome<null>>;
  /** Asks a saved agent one question the way a run would. An empty question is the engine's own. */
  /** `model` is what to ask it on in place of the model in its code. */
  tryAgent(
    repo: string,
    agent: string,
    question: string,
    model?: string | null,
  ): Promise<Outcome<Tried>>;
  cancelTry(): Promise<void>;
  /** `model` reads the agent; null for the engine's own choice, the person's Claude Code or Codex. */
  suggest(
    repo: string,
    agent: string,
    again: boolean,
    model: string | null,
  ): Promise<Outcome<SuggestResult>>;
  /**
   * `userModel` plays the customer in evals that have one; null for the others. `grader` grades the answers in evals
   * without one; null for the engine's own choice, the person's Claude Code or Codex.
   */
  run(
    repo: string,
    evalId: string,
    agent: string,
    tasks: TaskCount,
    userModel: string | null,
    grader: string | null,
    how: RunHow,
  ): Promise<Outcome<RunResult>>;
  /** Calls `listener` as the running eval's tasks end. Returns a function that stops it. */
  onRunProgress(listener: (progress: RunProgress) => void): () => void;
  /** Past runs in the repository, newest first. */
  results(repo: string): Promise<Outcome<RunResult[]>>;
  /** What a run's tasks said, from its log: all of them, or only `task`. `log` is one that `results` or `run` gave. */
  showRun(repo: string, log: string, task: TaskKey | null): Promise<Outcome<RunTranscript>>;
  /** The page that sharing a run would save, built in the main process from the engine's own results. */
  sharePreview(repo: string, log: string, options: ShareOptions): Promise<Outcome<SharePreview>>;
  /**
   * Saves a preview's page, byte for byte, where the person picks in the Save dialog. Resolves to the saved file's
   * name, or null when they cancel. A saved preview's token is spent.
   */
  shareSave(token: string): Promise<Outcome<string | null>>;
  /** Stops the finds, suggestions and result reads still running for a repository the person left. */
  leaveRepo(repo: string): Promise<void>;
  cancelRun(): Promise<void>;
  copyText(text: string): Promise<void>;
  openLink(url: string): Promise<void>;
  /** Opens a new GitHub issue in the browser, with the app's version and the system filled in. */
  sendFeedback(): Promise<void>;
  showLog(path: string): Promise<void>;
  /** Calls `listener` with each thing the menu bar asks of the window. Returns a function that stops it. */
  onCommand(listener: (command: WindowCommand) => void): () => void;
  /** Tells the main process what the menus should show. */
  windowState(state: WindowState): Promise<void>;
}

export const UV_INSTALL_URL = 'https://docs.astral.sh/uv/';
export const AGENTS_FILE_URL = 'https://github.com/corridor/gg-evals#gg-evalyaml';
export const DEFAULT_TASKS = 5;
/** Tasks the engine runs at the same time, its own TASKS_AT_ONCE. */
export const TASKS_AT_ONCE = 4;
/** Fewer graded tasks than this is only a first look. */
export const FIRST_LOOK = 20;
export const MAX_TASKS = 1_000_000;
export const MAX_MODEL_NAME = 200;
export const MAX_QUESTION = 10_000;

/** The CLI that runs a model of the person's own Claude Code or Codex, or null for any other model. */
export function cliOf(model: string): CliName | null {
  if (/^claude-code\//i.test(model)) return 'claude';
  return /^codex\//i.test(model) ? 'codex' : null;
}

/** A model of the person's own CLIs, as the engine takes it. */
const CLI_MODEL = /^(claude-code|codex)\/[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$/;

/** What the engine grades with when no grader is named, by the CLI it finds. */
export const DEFAULT_GRADERS: Record<CliName, string> = {
  claude: 'claude-code/claude-sonnet-5-5',
  codex: 'codex/gpt-6.1-terra',
};

/**
 * Claude Code's names for its newest model of each kind, as the engine has them. The first is what the engine runs a
 * Claude Code agent on when nothing says.
 */
export const CLAUDE_NAMES = ['sonnet', 'opus', 'haiku', 'fable'] as const;

/** Whether the engine picks this grader by itself. */
export const isDefaultGrader = (model: string): boolean =>
  Object.values(DEFAULT_GRADERS).some((own) => sameModel(own, model));

/** What a model is called now: runs from before gg-eval ran the CLIs itself have both of theirs as gg-login/MODEL. */
export function newName(model: string): string {
  const old = /^gg-login\/(.*)$/is.exec(model)?.[1];
  if (old === undefined) return model;
  return `${old.startsWith('gpt-') ? 'codex' : 'claude-code'}/${old}`;
}

/**
 * Whether two runs were on the same model, by the names that they have. A name without a date can be any version of its
 * model, so it is the same as each of them, but two dates are two versions.
 */
export function sameModel(a: string, b: string): boolean {
  const [one, other] = [newName(a), newName(b)];
  const undated = (name: string) => name.replace(/[-@](\d{8}|\d{4}-\d{2}-\d{2})$/, '');
  return one === other || one === undated(other) || undated(one) === other;
}

/**
 * Why a customer model can't go on the engine's command line, or null when it can. A conservative set of
 * characters, since it goes into `--user-model=`. The window says it by the field; the main process refuses with it.
 */
export function customerModelProblem(name: string): string | null {
  if (name.trim() === '') return 'Enter the model that plays the customer, as PROVIDER/MODEL.';
  if (cliOf(newName(name)) === 'codex')
    return "Codex can't play the customer, as it adds instructions of its own.";
  return oldOrWrong(name) ?? modelProblem(name);
}

/**
 * Why a grader can't go on the engine's command line, or null when it can. The same characters as a customer model,
 * and, as the engine has it, any provider but gg-agent, which is the agent itself.
 */
export function graderModelProblem(name: string): string | null {
  if (/^gg-agent\//i.test(name)) return "gg-agent is your agent, so it can't grade itself.";
  return oldOrWrong(name) ?? modelProblem(name);
}

/** What is wrong with the name of one of Claude Code's or Codex's models. */
function oldOrWrong(name: string): string | null {
  if (newName(name) !== name)
    return `gg-eval runs Claude Code and Codex itself now, so this is called ${newName(name)}.`;
  if (cliOf(name) !== null && !CLI_MODEL.test(name))
    return 'Write it as claude-code/MODEL or codex/MODEL, such as claude-code/claude-sonnet-5-5.';
  return null;
}

/** Why a model can't be given to a Claude Code agent, or null when it can. */
export function agentModelProblem(name: string): string | null {
  return CLI_MODEL.test(`claude-code/${name}`)
    ? null
    : 'Write only the model, such as opus or claude-opus-5-6.';
}

function modelProblem(name: string): string | null {
  if (name.length > MAX_MODEL_NAME) return 'That model name is too long.';
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9._:@+/-]+$/.test(name))
    return 'Write the model as PROVIDER/MODEL, such as openai/gpt-4.1-2025-04-14.';
  return null;
}
