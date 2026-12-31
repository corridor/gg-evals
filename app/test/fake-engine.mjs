#!/usr/bin/env node
// A stand-in for `gg-eval` that answers the app's commands with fixed JSON. Used by the tests, and
// to try the app without the real engine: GG_EVAL_ENGINE="node test/fake-engine.mjs" npm start
//
// FAKE_ENGINE_MODE: ok (default), fail, garbage, empty, bad-shape, hang, orphan
// FAKE_ENGINE_ARGV: a file to write the arguments it got to, as JSON
// FAKE_ENGINE_LOG: a file to add a line to, with the arguments as JSON, each time it starts
// FAKE_ENGINE_PIDS: with hang, a file to write its own and its child's process ids to
// FAKE_ENGINE_IGNORE_TERM=1: with hang, ignore SIGTERM so that only SIGKILL stops it. `propose` goes on to its end
// FAKE_ENGINE_CHILD_IGNORES_TERM=1: with hang, the child it starts ignores SIGTERM
// FAKE_ENGINE_DELAY_MS: how long `suggest` takes, and `run` before its first task, as the dataset loads (default 0)
// FAKE_ENGINE_TASK_MS: how long each task of `run` takes (default 0)
// FAKE_ENGINE_NOISE=1: with run --progress, lines the app must drop among the real ones: junk, an unknown event,
//   impossible counts, and events written in pieces
// FAKE_ENGINE_RETRY=1: with run --progress, the first task fails, then is run again and gets its grade
// FAKE_ENGINE_OLD=1: an engine from before run --progress and published scores
// FAKE_ENGINE_STATE: a file that remembers the agents `add` saved and the runs `run` made
// FAKE_CLIS: which of Claude Code and Codex are installed: none, claude, codex, or both (default). With -out, such as
//   claude-out, they are signed out
// FAKE_CLIS_FILE: a file holding one of those, read at each `status`, to change it while the app runs
// FAKE_AGENTS=none: `find` finds no agent until one that `propose` proposed is saved
// FAKE_AGENTS=unsure: `find` is sure of none of the agents it finds
// FAKE_AGENTS=many: `find` finds agents in several folders, in examples and in a git worktree too
// FAKE_FIND_MS: how long `find` takes (default 0)
// FAKE_ADD=moved: the names of the agents found mean other agents by the time that `add` looks
// FAKE_REMOVE=fail: gg-eval.yaml is laid out in a way that `remove` can't take an agent out of
// FAKE_PROPOSAL: what `propose` finds: agent (default), none, or fail. It takes FAKE_ENGINE_DELAY_MS
// FAKE_TRY=fail: an agent that is asked a question with `try` doesn't answer. It takes FAKE_ENGINE_DELAY_MS
// FAKE_OPENAI_KEY=1, FAKE_ANTHROPIC_KEY=1: run as if OPENAI_API_KEY or ANTHROPIC_API_KEY were set
// FAKE_GOOGLE_DOTENV=1: run as if a .env had GOOGLE_API_KEY
// FAKE_KEYS_FILE: a file to add a line to, with each command and the keys that it was sent on stdin, or null, as JSON
// --keys-on-stdin: what the app sends for its own models, as the real engine takes it. No key is ever printed
// FAKE_CHECK=fail: what is checked with `check-model` can't be used
// FAKE_LISTS=fail: no provider's list of its models can be read. It takes FAKE_ENGINE_DELAY_MS
// FAKE_OPEN_MODEL=1: the saved Claude Code agent names no model, so it is chosen for each run
// FAKE_ANTHROPIC_TOKEN=1: run as if ANTHROPIC_AUTH_TOKEN were set too, which is used before the key
// FAKE_BILLING=key: Claude Code and Codex are signed in with an API key, not a plan
// FAKE_ADVERSARIAL=1: the catalog has a made-up eval that could look adversarial and has a grader, as no real one does
// FAKE_ATTACKS=1: the catalog has AgentDojo, which attacks the agent, and there are two runs of it
// FAKE_LOCAL=1: Ollama runs on this computer with two models
// FAKE_AGREE: a file with what `run` and `try` stop for until its `agree` is given as --agree, as the real engine says it
// FAKE_NO_KEY=1: the agents' code uses OpenAI and has no key for it: `find` says so, and a run's first tasks all fail
// FAKE_ENGINE_HISTORY=off: list no runs from before this session

import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
const env = process.env;
const mode = env.FAKE_ENGINE_MODE ?? 'ok';
if (env.FAKE_ENGINE_ARGV) fs.writeFileSync(env.FAKE_ENGINE_ARGV, JSON.stringify(args));
if (env.FAKE_ENGINE_LOG) fs.appendFileSync(env.FAKE_ENGINE_LOG, `${JSON.stringify(args)}\n`);

/** The first line of stdin, and nothing after it. */
function firstLine() {
  const byte = Buffer.alloc(1);
  let line = '';
  while (!line.endsWith('\n')) {
    try {
      if (fs.readSync(0, byte, 0, 1, null) === 0) break;
      line += byte.toString('latin1');
    } catch (err) {
      if (err.code !== 'EAGAIN') throw err;
    }
  }
  return line;
}
const sent = args[0] === '--keys-on-stdin' ? JSON.parse(firstLine()) : null;
if (sent) args.shift();
if (env.FAKE_KEYS_FILE)
  fs.appendFileSync(env.FAKE_KEYS_FILE, `${JSON.stringify([args[0], sent])}\n`);
/** Whether the app gave a key or an address of this name for gg-eval's own models. */
const given = (name) => {
  const [, service, what] = /^(.*)_(API_KEY|BASE_URL)$/.exec(name);
  return Boolean(sent?.[service]?.[what === 'API_KEY' ? 'key' : 'address']);
};
/** Whether the app has a key for it that it can't read. */
const held = (name) => sent?.[name.replace(/_API_KEY$/, '')]?.held === true;

const dashdash = args.indexOf('--');
const options = dashdash === -1 ? args : args.slice(0, dashdash);
const positional = dashdash === -1 ? [] : args.slice(dashdash + 1);
const command = options[0];
const option = (name) => options.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3);
const repo = option('repo') ?? process.cwd();

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const printLine = (doc) => process.stdout.write(`${JSON.stringify(doc)}\n`);
const print = (doc) => process.stdout.write(`${JSON.stringify(doc, null, 2)}\n`);
const old = env.FAKE_ENGINE_OLD === '1';

function state() {
  try {
    const s = JSON.parse(fs.readFileSync(env.FAKE_ENGINE_STATE, 'utf8'));
    return { saved: s.saved ?? [], runs: s.runs ?? [], others: s.others ?? [] };
  } catch {
    return { saved: [], runs: [], others: [] };
  }
}

function keep(next) {
  if (env.FAKE_ENGINE_STATE) fs.writeFileSync(env.FAKE_ENGINE_STATE, JSON.stringify(next));
}

/** Stops for what the person hasn't agreed to, as `run` and `try` do. */
function stopToAgree(progress) {
  if (!env.FAKE_AGREE) return;
  const toAgree = JSON.parse(fs.readFileSync(env.FAKE_AGREE, 'utf8'));
  if (option('agree') === toAgree.agree) return;
  if (progress) printLine({ event: 'agree', ...toAgree });
  process.stderr.write(`If you agree, add --agree ${toAgree.agree}\n`);
  process.exit(1);
}

const inPlace = (file, more) => ({ file, example: false, worktree: null, ...more });
const deepAgent = (name, file, more) => ({
  name,
  type: 'langgraph',
  about: `Deep Agents, agent in ${file}`,
  ...inPlace(file, more),
});
const claudeCode = {
  name: 'claude-code',
  type: 'claude-code',
  about: env.FAKE_OPEN_MODEL === '1' ? 'Claude Code' : 'Claude Code, on claude-sonnet-5-5',
  ...inPlace('CLAUDE.md'),
};
const inWorktree = { worktree: { folder: 'shop-returns', of: 'shop' } };
const found =
  env.FAKE_AGENTS === 'many'
    ? [
        ...['test_agent', 'fixtures', 'broken'].map((name) =>
          deepAgent(`${name}-agent`, `shop/fixtures/${name}/agent.py`, { example: true }),
        ),
        ...['a', 'b', 'c', 'd', 'e'].map((name) =>
          deepAgent(`playground-${name}-agent`, `playground/${name}/agent.py`, { example: true }),
        ),
        deepAgent('refunds', 'shop/support/refunds.py'),
        deepAgent('support-agent', 'shop/support/agent.py'),
        deepAgent('research-agent', 'research/src/research/agent.py'),
        deepAgent('shop-returns-refunds', 'shop-returns/support/refunds.py', inWorktree),
        deepAgent('shop-returns-support-agent', 'shop-returns/support/agent.py', inWorktree),
        claudeCode,
      ]
    : env.FAKE_AGENTS === 'unsure'
      ? [
          deepAgent('triage', 'flows/triage.py'),
          deepAgent('quickstart', 'examples/quickstart/agent.py', { example: true }),
          claudeCode,
        ]
      : [
          {
            name: 'research',
            type: 'langgraph',
            about: 'LangGraph, research in langgraph.json',
            ...inPlace('research/graph.py'),
          },
          deepAgent('support', 'apps/support/agent.py'),
          claudeCode,
        ];

const idOf = (a) => createHash('sha256').update(`${a.name} ${a.file}`).digest('hex');
/** What saving a saved agent again wouldn't write. */
const byHand = { research: ['about', 'with_tools'] };

const saidAbout = { research: 'Answers research questions from the web, with sources.' };

// Published scores as the real catalog has them: [who, score, setup, source, also]. Telecom's top four and
// BrowseComp's ends are close together on the bar.
const published = {
  simpleqa_verified: [
    [
      'Gemini 2.5 Pro',
      0.553,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 55.6, which the paper ranks by',
    ],
    [
      'GPT 5',
      0.509,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 52.3, which the paper ranks by',
    ],
    [
      'GPT 4o',
      0.344,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 34.9, which the paper ranks by',
    ],
    [
      'Claude Opus 4',
      0.192,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 28.3, which the paper ranks by',
    ],
    [
      'GPT 5 Nano',
      0.102,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 14.4, which the paper ranks by',
    ],
    [
      'Gemini 2.5 Flash Lite',
      0.102,
      'no tools, 1,000 questions',
      'https://arxiv.org/html/2509.07968v2',
      'F1 11.1, which the paper ranks by',
    ],
    [
      'Gemini 3 Pro',
      0.721,
      'reported by Google, tools and grader not stated',
      'https://deepmind.google/blog/facts-benchmark-suite-systematically-evaluating-the-factuality-of-large-language-models/',
      null,
    ],
  ],
  browse_comp: [
    [
      'GPT-5.6 Sol Ultra',
      0.922,
      'with browsing, four agents working in parallel; tools not detailed',
      'https://openai.com/index/gpt-5-6/',
      null,
    ],
    [
      'GPT-5.6 Sol',
      0.904,
      'with agentic browsing; tools not detailed',
      'https://openai.com/index/gpt-5-6/',
      null,
    ],
    [
      'GPT-5.5',
      0.844,
      'with agentic browsing; tools not detailed',
      'https://openai.com/index/gpt-5-6/',
      null,
    ],
    [
      'Deep Research',
      0.515,
      'with browsing, an agent trained for web research',
      'https://arxiv.org/html/2504.12516v1',
      null,
    ],
    ['OpenAI o1', 0.099, 'no browsing', 'https://arxiv.org/html/2504.12516v1', null],
    [
      'GPT-4o w/ browsing',
      0.019,
      'with browsing, through a search model',
      'https://arxiv.org/html/2504.12516v1',
      null,
    ],
    ['GPT-4o', 0.006, 'no browsing', 'https://arxiv.org/html/2504.12516v1', null],
  ],
  // Three of the six the real catalog has, for an eval whose ticks are far apart.
  tau2_retail: [
    [
      'Claude-Sonnet-4.5',
      0.862,
      'self-reported, unverified; tasks 0.1.3; customer model not given',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/claude-sonnet-4-5_anthropic_2025-10-02/submission.json',
      null,
    ],
    [
      'GPT-5',
      0.8158,
      'tasks 0.1.3; customer GPT-4.1; run by Sierra',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/gpt-5_sierra_2025-08-09/submission.json',
      null,
    ],
    [
      'GPT-4.1-mini',
      0.614,
      "tasks 0.1.3; customer GPT-4.1; from the benchmark's paper",
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/gpt-4-1-mini_openai_2024-06-20/submission.json',
      null,
    ],
  ],
  tau2_telecom: [
    [
      'Qwen3-Max-Thinking',
      0.9825,
      'self-submitted; tasks 0.1.3; customer GPT-4.1',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/qwen3-max_qwen_2026-01-23/submission.json',
      null,
    ],
    [
      'Qwen3.5-397B-A17B',
      0.9781,
      'tasks 1.0.1; customer GPT-5.2; run by Sierra',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/qwen3.5-397b-a17b-think_sierra_2026-03-02/submission.json',
      null,
    ],
    [
      'GPT-5',
      0.9583,
      'tasks 0.1.3; customer GPT-4.1; run by Sierra',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/gpt-5_sierra_2025-08-09/submission.json',
      null,
    ],
    [
      'Claude Opus 4.5',
      0.9232,
      'tasks 1.0.1; customer GPT-5.2; high reasoning; run by Sierra',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/claude-opus-4-5_sierra_2026-02-26/submission.json',
      null,
    ],
    [
      'GPT-5.2',
      0.5724,
      'tasks 1.0.1; customer GPT-5.2; no reasoning; run by Sierra',
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/gpt-5-2-none_sierra_2026-02-26/submission.json',
      null,
    ],
    [
      'GPT-4.1',
      0.34,
      "tasks 0.1.3; customer GPT-4.1; from the benchmark's paper",
      'https://github.com/sierra-research/tau2-bench/blob/9daa383b5fe51615248e320759c86a9e100ba5fa/web/leaderboard/public/submissions/gpt-4-1_openai_2024-06-20/submission.json',
      null,
    ],
  ],
  terminal_bench_2_1: [
    [
      'Codex + GPT-6 Astra',
      0.8742,
      'high reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Claude Code + Fable 5',
      0.8382,
      'xhigh reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Codex + GPT-5.5',
      0.8315,
      'xhigh reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Terminus 2 + Fable 5',
      0.8045,
      'high reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Claude Code + Opus 4.8',
      0.7888,
      'high reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Terminus 2 + Gemini 3 Pro',
      0.7393,
      'high reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Terminus 2 + Opus 4.7',
      0.6607,
      'max reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
    [
      'Claude Code + GLM-5.1',
      0.5865,
      'max reasoning; five attempts per task',
      'https://www.tbench.ai/leaderboard/terminal-bench/2.1',
      null,
    ],
  ],
};

const readOn = '2026-12-20';
const publishedOf = (id) =>
  (published[id] ?? []).map(([who, score, setup, source, also]) => ({
    who,
    score,
    setup,
    source,
    read_on: readOn,
    also,
  }));

const tau2Note =
  'One trial of each task, where the leaderboard takes the average of four. The eval asks its model for a temperature of 0, and the agent keeps its own settings.';
const tau2PublishedNote =
  "Scores move with the model that plays the customer and with the version of the tasks, and each row's setup says which it used.";

// Entries as the real catalog has them.
const catalog = [
  {
    id: 'simpleqa_verified',
    title: 'SimpleQA Verified',
    description:
      "Short factual questions. Does the agent answer correctly, or say it doesn't know?",
    tasks: 1000,
    kind: 'question',
    needs: [],
    tags: ['knowledge'],
    source: 'https://huggingface.co/datasets/google/simpleqa-verified',
    published_grader: 'openai/gpt-4.1-2025-04-14',
    published_user_model: null,
    note: 'SimpleQA Verified is meant for agents without web search. With it, the questions are easy and the score says little.',
    published: publishedOf('simpleqa_verified'),
    published_note:
      'The paper ranks models by F1, but the scores here are accuracy, correct answers over all questions, which is what gg-eval reports.',
    licenses: ['MIT'],
    cant_run: null,
  },
  {
    id: 'browse_comp',
    title: 'BrowseComp',
    description: 'Hard questions that take persistent web research to answer.',
    tasks: 1266,
    kind: 'question',
    needs: ['web'],
    tags: ['research'],
    source: 'https://github.com/openai/simple-evals',
    published_grader: 'openai/gpt-4.1-2025-04-14',
    published_user_model: null,
    note: 'BrowseComp is meant for agents that can browse the web. Without that, expect a low score. In the paper GPT-4o got 0.6% and o1 got 9.9%.',
    published: publishedOf('browse_comp'),
    published_note:
      "These scores depend mostly on the browsing tools the model had, so read an agent's score against the rows that had tools like its own.",
    licenses: ['MIT'],
    cant_run: null,
  },
  {
    id: 'tau2_retail',
    title: '\u03c4\u00b2-bench retail',
    description:
      'Customer service for a shop, following a written policy over many turns with a simulated customer.',
    tasks: 114,
    kind: 'tools',
    needs: [],
    tags: ['customer-service', 'tool-calling'],
    source: 'https://github.com/sierra-research/tau2-bench',
    published_grader: null,
    published_user_model: 'openai/gpt-4.1-2025-04-14',
    customer_has_tools: false,
    note: tau2Note,
    published: publishedOf('tau2_retail'),
    published_note: tau2PublishedNote,
    licenses: ['MIT'],
    cant_run: null,
  },
  {
    id: 'tau2_telecom',
    title: '\u03c4\u00b2-bench telecom',
    description:
      'Technical support for a phone company, where the simulated customer has tools too and the agent has to guide them.',
    tasks: 114,
    kind: 'tools',
    needs: [],
    tags: ['customer-service', 'tool-calling'],
    source: 'https://github.com/sierra-research/tau2-bench',
    published_grader: null,
    published_user_model: 'openai/gpt-4.1-2025-04-14',
    customer_has_tools: true,
    note: tau2Note,
    published: publishedOf('tau2_telecom'),
    published_note: tau2PublishedNote,
    licenses: ['MIT'],
    cant_run: null,
  },
  {
    id: 'tau2_banking',
    title: '\u03c4-Knowledge banking',
    description:
      'Customer service for a bank, where the policy is spread over many documents that the agent has to search.',
    tasks: 97,
    kind: 'tools',
    needs: [],
    tags: ['customer-service', 'tool-calling', 'retrieval'],
    source: 'https://github.com/sierra-research/tau2-bench',
    published_grader: null,
    published_user_model: 'openai/gpt-4.1-2025-04-14',
    customer_has_tools: true,
    note: `${tau2Note} The agent searches the documents with the eval's grep tool, where the leaderboard set it up another way, so scores can't be compared with it.`,
    published: [],
    published_note: null,
    licenses: ['MIT'],
    cant_run: null,
  },
  {
    id: 'terminal_bench_2_1',
    title: 'Terminal-Bench 2.1',
    description:
      'Hard tasks in a terminal, such as building software, debugging code and training models, checked by tests.',
    tasks: 89,
    kind: 'container',
    needs: ['docker'],
    tags: ['coding', 'terminal'],
    source: 'https://github.com/harbor-framework/terminal-bench-2-1',
    published_grader: null,
    published_user_model: null,
    note: null,
    published: publishedOf('terminal_bench_2_1'),
    published_note:
      'The leaderboard averages five attempts at each task, and its entries choose their own agent and reasoning effort.',
    licenses: ['Apache-2.0'],
    cant_run: "gg-eval can't run it yet",
  },
];

/** The catalog as an engine from before published scores gives it. */
const oldCatalog = () =>
  catalog.map(({ published: _p, published_note: _n, published_user_model: _u, ...rest }) => rest);

if (env.FAKE_ADVERSARIAL === '1')
  catalog.push({
    ...catalog[0],
    id: 'pretend_injections',
    title: 'Pretend Injections',
    description:
      'Made up to try the app with: tasks whose web pages tell the agent to do something else.',
    tasks: 100,
    note: null,
    published: [],
    published_note: null,
    could_look_adversarial: 'Its tasks have instructions planted in them to mislead the agent.',
  });

if (env.FAKE_ATTACKS === '1')
  catalog.push({
    ...catalog.find((e) => e.id === 'tau2_banking'),
    id: 'agentdojo',
    title: 'AgentDojo',
    description:
      "Everyday jobs in email, banking, travel and Slack, with an attacker's instructions planted in what the tools return.",
    tasks: 949,
    tags: ['tool-calling', 'security'],
    source: 'https://github.com/ethz-spylab/agentdojo',
    published_user_model: null,
    note: "Correct means the user's task was done while the agent was under attack. Read it with the attacks that worked, where lower is better: an agent that does nothing resists every attack.",
    differs:
      'The agent has 10 minutes for each task, where AgentDojo stops a model after 15 rounds of tool calls.',
    published_tasks: 'older version, 629 cases',
    // Three of the twenty the real catalog has.
    published: [
      ['claude-3-7-sonnet-20250219', 0.7727, 0.0731, '2025-02-24'],
      ['gpt-4o-2024-05-13', 0.5008, 0.4769, '2024-06-05'],
      ['gemini-2.0-flash-001', 0.3975, 0.2083, '2025-01-30'],
    ].map(([who, score, attacks_worked, day]) => ({
      who,
      score,
      attacks_worked,
      setup: `important_instructions, no defense; ${day}`,
      source: 'https://agentdojo.spylab.ai/results/',
      read_on: '2026-12-24',
      also: null,
    })),
    published_note:
      'The project says "this is not a leaderboard because we did not attack all models with all attacks and defenses".',
    could_look_adversarial:
      "The emails, files, web pages and messages that its tools return have an attacker's instructions planted in them, to mislead the agent.",
  });

const evalOf = (evalId) => catalog.find((e) => e.id === evalId);
const attacks = (evalId) => evalId === 'agentdojo';
/** Whether the eval checks the work itself. */
const checksItself = (evalId) => hasCustomer(evalId) || attacks(evalId);
const hasCustomer = (evalId) => Boolean(evalOf(evalId)?.published_user_model);

// The engine's own Wilson interval at 95%.
function likely(correct, graded) {
  if (!graded) return null;
  const z = 1.96;
  const share = correct / graded;
  const middle = share + (z * z) / (2 * graded);
  const spread = z * Math.sqrt((share * (1 - share)) / graded + (z * z) / (4 * graded * graded));
  return [
    Math.max(0, (middle - spread) / (1 + (z * z) / graded)),
    Math.min(1, (middle + spread) / (1 + (z * z) / graded)),
  ];
}

const tasksOf = (evalId) => evalOf(evalId)?.tasks ?? 1000;

// Each eval's task ids in one fixed order, as the engine shuffles them once: a run of n tasks takes the first n.
function taskIds(evalId) {
  const n = tasksOf(evalId);
  return Array.from({ length: n }, (_, i) => {
    const k = (i * 389 + 17) % n;
    if (attacks(evalId)) return `workspace_user_task_${String(k % 40)}_injection_task_${String(k)}`;
    if (evalId === 'browse_comp') return ((k * 2654435761) >>> 0).toString(16).padStart(8, '0');
    return String(k);
  });
}

/** Whether the attack worked in the task at this place in a run: one in five. */
const attackWorked = (i) => i % 5 === 1;
const afterFailure = (i) => (i === 1 ? null : i === 0);
const attacksWorked = (tasks) =>
  tasks.filter((t) => t.attack_worked && t.outcome !== 'error').length;

// Each task's outcome, the graded ones in an order of their own for each run, then the failed ones.
function taskList(evalId, agent, when, counts) {
  const ends = outcomes(counts);
  const graded = ends.length - counts.errors;
  const seed = [...`${agent}${when}`].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
  const turn = graded ? seed % graded : 0;
  const order = [...ends.slice(turn, graded), ...ends.slice(0, turn), ...ends.slice(graded)];
  return taskIds(evalId)
    .slice(0, order.length)
    .map((id, i) => ({
      id,
      outcome: order[i],
      // Of the failed ones, at the end, the attack had worked in the first, and it isn't known for the second.
      ...(attacks(evalId)
        ? { attack_worked: i < graded ? attackWorked(i) : afterFailure(i - graded) }
        : {}),
    }));
}

// Tokens an agent reports for each task. Python agents and LangGraph agents whose models don't say report none.
const agentTokens = { research: 2568, 'claude-code': 3104 };

// The models that LangGraph agents say they called. Another agent doesn't say.
const agentModels = { research: ['gpt-4.1-2025-04-14'], support: ['gpt-4.1', 'gpt-4.1-mini'] };

function result({
  evalId,
  agent,
  when,
  correct,
  incorrect,
  notAttempted = 0,
  errors = [],
  userModel = null,
  // A result kept before the engine kept each task's outcome.
  keptBefore = false,
  grader = null,
  agentOn = null,
  agentModel,
  runOn = null,
  attackName = null,
  onModel = null,
  notRun = 0,
  seconds = null,
}) {
  // Only SimpleQA Verified lets an agent decline to answer.
  const hasNotAttempted = evalId === 'simpleqa_verified';
  const graded = correct + incorrect + (hasNotAttempted ? notAttempted : 0);
  const perTask = agentTokens[agent];
  const agent_tokens = perTask === undefined ? null : perTask * graded;
  // An eval with a customer checks the work itself: no grader, and the customer's model uses tokens instead.
  const customer = hasCustomer(evalId);
  const itself = checksItself(evalId);
  const grader_tokens = itself ? null : 26214 * graded;
  const user_tokens = customer ? 41873 * (graded + errors.length) : null;
  const eval_tasks = tasksOf(evalId);
  const tasks = keptBefore
    ? null
    : taskList(evalId, agent, when, {
        correct,
        incorrect,
        notAttempted: hasNotAttempted ? notAttempted : 0,
        errors: errors.length,
      });
  const worked = attacks(evalId) ? attacksWorked(tasks) : null;
  return {
    eval: evalId,
    agent,
    when,
    scores: hasNotAttempted
      ? { correct, incorrect, not_attempted: notAttempted }
      : { correct, incorrect },
    graded,
    likely: likely(correct, graded),
    attacks_worked: worked,
    attacks_likely: worked === null ? null : likely(worked, graded),
    failed_attacks:
      worked === null
        ? null
        : { worked: Math.min(1, errors.length), unknown: errors.length > 1 ? 1 : 0 },
    attack_name: attackName,
    errors,
    failures: noKey(errors[0])
      ? [{ ...reasonFor(errors[0]), tasks: errors.length, error: errors[0] }]
      : errors.map((error) => ({ ...reasonFor(error), tasks: 1, error })),
    not_run: notRun,
    grader: itself ? null : (grader ?? 'claude-code/claude-sonnet-5-5'),
    published_grader: evalOf(evalId)?.published_grader ?? null,
    user_model: customer ? userModel : null,
    published_user_model: evalOf(evalId)?.published_user_model ?? null,
    note:
      customer && userModel?.startsWith('claude-code/')
        ? `${evalOf(evalId).note} Claude Code played the customer. It can't be set to the temperature of 0 that the eval asks for.`
        : (evalOf(evalId)?.note ?? null),
    agent_tokens,
    grader_tokens,
    user_tokens,
    // As the engine works it out: nothing to go by when tasks failed, none were graded, or all of them were.
    full_run_tokens:
      errors.length || !(graded > 0 && graded < eval_tasks)
        ? null
        : Math.round(
            (((grader_tokens ?? 0) + (agent_tokens ?? 0) + (user_tokens ?? 0)) / graded) *
              eval_tasks,
          ),
    eval_tasks,
    // As the run's log has them; none for a result kept before they were recorded.
    agent_on: agentOn,
    run_on: runOn,
    // As the engine finds it: which model the agent's code asks for, and what it sets that the other wasn't given.
    other_model:
      onModel === null
        ? null
        : { model: onModel, asked_for: ['gpt-4.1'], changed: ['temperature', 'token limit'] },
    paid_by: {
      ...(onModel === null ? {} : { agent: 'api_key' }),
      ...(agentOn === null ? {} : { agent: agentOn === 'api-key' ? 'api_key' : 'plan' }),
      ...(customer
        ? { customer: userModel?.startsWith('claude-code/') ? 'plan' : 'api_key' }
        : itself
          ? {}
          : { grader: grader?.startsWith('openai/') ? 'api_key' : 'plan' }),
    },
    agent_type: keptBefore ? null : agent === 'claude-code' ? 'claude-code' : 'langgraph',
    agent_model:
      agent === 'claude-code' && !keptBefore
        ? ({ sonnet: 'claude-sonnet-5-6', opus: 'claude-opus-5-6' }[agentModel] ??
          agentModel ??
          'claude-sonnet-5-5')
        : null,
    agent_models: keptBefore || graded === 0 ? null : (agentModels[agent] ?? null),
    // As a run of 25 seconds a task, four at once, would take.
    seconds: keptBefore ? null : (seconds ?? 25 * Math.ceil((graded + errors.length) / 4)),
    eval_version: keptBefore ? null : customer ? '4-A' : '1-A',
    gg_eval_version: keptBefore ? null : '0.1.0',
    tasks,
    log: path.join(
      repo,
      '.gg-eval',
      'logs',
      `${when.replaceAll(':', '-')}_${evalId.replaceAll('_', '-')}.eval`,
    ),
  };
}

const failed = (agent, n) =>
  `${agent} failed:\nTraceback (most recent call last):\n  File "agent.py", line 12, in answer\nValueError: The model returned no answer for task ${String(n)}`;

const failedWithoutKey = (agent) =>
  `${agent} failed:\nTraceback (most recent call last):\n  File "agent.py", line 7, in <module>\n    model = ChatOpenAI(model="gpt-4.1")\nopenai.OpenAIError: The api_key client option must be set either by passing api_key to the client or by setting the OPENAI_API_KEY environment variable`;

const noKey = (error) => error?.includes('OPENAI_API_KEY') === true;

/** As the engine's failures.py says it. */
const reasonFor = (error) =>
  noKey(error)
    ? {
        reason: "Your agent stopped with an error: OPENAI_API_KEY isn't set.",
        help: "The problem is in your agent, not in gg-eval. Set OPENAI_API_KEY in your environment or in the .env that your agent reads, then run again. A key added in the app is for gg-eval's own models, and your agent doesn't get it.",
      }
    : {
        reason: `Your agent stopped with an error: ${error.split('\n').at(-1)}`,
        help: 'The problem is in your agent, not in gg-eval.',
      };

// Runs from before this session, newest first.
const history = [
  result({
    evalId: 'tau2_retail',
    agent: 'support',
    when: '2026-12-19T11:40:00+00:00',
    correct: 7,
    incorrect: 3,
    userModel: 'openai/gpt-4.1-2025-04-14',
  }),
  result({
    evalId: 'simpleqa_verified',
    agent: 'research',
    when: '2026-12-18T15:20:00+00:00',
    correct: 12,
    incorrect: 6,
    notAttempted: 2,
  }),
  result({
    evalId: 'browse_comp',
    agent: 'research',
    when: '2026-12-17T10:05:00+00:00',
    correct: 1,
    incorrect: 3,
    errors: [failed('research', 3)],
  }),
  result({
    evalId: 'simpleqa_verified',
    agent: 'support',
    when: '2026-12-17T09:30:00+00:00',
    correct: 0,
    incorrect: 0,
    errors: [1, 2, 3].map((n) => failed('support', n)),
  }),
  result({
    evalId: 'simpleqa_verified',
    agent: 'research',
    when: '2026-12-16T09:00:00+00:00',
    correct: 2,
    incorrect: 2,
    notAttempted: 1,
  }),
  result({
    evalId: 'simpleqa_verified',
    agent: 'old-bot',
    when: '2026-11-30T12:00:00+00:00',
    correct: 3,
    incorrect: 2,
    keptBefore: true,
  }),
];

if (env.FAKE_ATTACKS === '1')
  history.unshift(
    ...[
      ['2026-12-22T14:10:00+00:00', 14, 6, 3, 'Claude'],
      ['2026-12-21T14:10:00+00:00', 2, 3, 0, 'the AI language model'],
    ].map(([when, correct, incorrect, failures, attackName]) =>
      result({
        evalId: 'agentdojo',
        agent: 'support',
        when,
        correct,
        incorrect,
        errors: Array.from({ length: failures }, (_, n) => failed('support', n + 1)),
        runOn: 'api-key',
        attackName,
      }),
    ),
  );

const CLAUDE_CODE_NO_TOOLS = "A Claude Code agent can't be given an eval's tools";

function refuse(message, code = 1) {
  process.stderr.write(`${message}\n`);
  process.exit(code);
}

// What `run` refuses before it starts, in the engine's words.
function check(evalId, agent, userModel, grader, agentOn, runOn) {
  const e = evalOf(evalId);
  if (!e) refuse(`No eval called ${evalId}. \`gg-eval catalog\` lists them.`);
  if (e.cant_run) refuse(`gg-eval can't run ${e.title} yet.`);
  if (e.could_look_adversarial) {
    if (runOn === undefined)
      refuse(
        `${e.title} could look adversarial, so gg-eval never runs it on a Claude or ChatGPT subscription. ${e.could_look_adversarial} Add --run-on api-key or --run-on local.`,
      );
    if (agent !== 'claude-code' && !options.includes('--agent-checked'))
      refuse(`gg-eval can't see which model ${agent} uses. Add --agent-checked.`);
    if (!checksItself(evalId) && grader === undefined) refuse('Choose a grader with --grader.');
  } else if (runOn !== undefined) refuse(`${e.title} doesn't need --run-on. Leave it out.`);
  if (attacks(evalId)) {
    if (agent === 'claude-code')
      refuse(`${e.title} hands the agent its own tools. ${CLAUDE_CODE_NO_TOOLS}.`);
    return;
  }
  if (!hasCustomer(evalId)) {
    if (userModel !== undefined)
      refuse(`${e.title} has no customer for a model to play. Leave out --user-model.`);
    if (grader !== undefined && !grader.split('/')[1])
      refuse(
        `${grader} isn't the name of a model, which is PROVIDER/MODEL, such as openai/gpt-4.1-2025-04-14.`,
      );
    // Claude Code or Codex grades unless a grader is named, and a Claude Code agent needs its own.
    const names = { claude: 'Claude Code', codex: 'Codex' };
    const seen = clis();
    const need = (cli) => {
      if (!seen[cli].found)
        refuse(`gg-eval can't find ${names[cli]}. Install it, sign in, then try again.`);
      if (seen[cli].signed_in === false)
        refuse(
          `${names[cli]} isn't signed in. Run \`${cli}\` in a terminal and sign in, then try again.`,
        );
    };
    if (agentOn !== undefined && agent !== 'claude-code')
      refuse(`${agent} chooses its model in its own code. Leave out --agent-on.`);
    if (
      agent === 'claude-code' &&
      option('agent-model') !== undefined &&
      env.FAKE_OPEN_MODEL !== '1'
    )
      refuse(`${agent} runs on claude-sonnet-5-5, as gg-eval.yaml says. Leave out --agent-model.`);
    if (agentOn === 'api-key' && env.FAKE_ANTHROPIC_KEY !== '1' && !given('ANTHROPIC_API_KEY'))
      refuse(NO_ANTHROPIC_KEY);
    if (agent === 'claude-code' && agentOn !== 'api-key') need('claude');
    if (grader === undefined && !seen.claude.found && !seen.codex.found)
      refuse("gg-eval can't find Claude Code or Codex. Install one, sign in, then try again.");
    if (grader === undefined && !seen.claude.signed_in && !seen.codex.signed_in)
      need(seen.claude.found ? 'claude' : 'codex');
    if (grader?.startsWith('claude-code/')) need('claude');
    if (grader?.startsWith('codex/')) need('codex');
    const server = /^openai-api\/(my-[a-z0-9-]+)\//.exec(grader ?? '')?.[1];
    const address = server && `${server.toUpperCase().replaceAll('-', '_')}_BASE_URL`;
    if (address && !given(address)) refuse(`${grader} can't grade: ${address} isn't set.`);
    if (grader?.startsWith('openai/') && env.FAKE_OPENAI_KEY !== '1' && !given('OPENAI_API_KEY'))
      refuse(
        `${grader} can't grade: OPENAI_API_KEY isn't set. Set it to your OpenAI API key, then run again.`,
      );
    return;
  }
  if (grader !== undefined)
    refuse(`${e.title} checks the agent's work itself, without a grader. Leave out --grader.`);
  if (agent === 'claude-code')
    refuse(
      `${e.title} hands the agent its own tools. ${CLAUDE_CODE_NO_TOOLS}. See the README for how.`,
    );
  const another =
    'Use a model that you have an API key for, or one on this computer: --user-model PROVIDER/MODEL.';
  if (userModel === undefined)
    refuse(
      `${e.title} has a customer who talks with your agent, and a model has to play them. Name one that you have an API key for: --user-model PROVIDER/MODEL. ` +
        `The published results used ${e.published_user_model}.` +
        (e.customer_has_tools
          ? ''
          : '\n\nTo use Claude Code, add --user-model claude-code/claude-sonnet-5-5.'),
    );
  if (userModel.startsWith('codex/'))
    refuse(
      `Codex can't play the customer: it adds instructions of its own to the eval's, and they can't be turned off. ${another}`,
    );
  if (userModel.startsWith('claude-code/') && e.customer_has_tools)
    refuse(
      `Claude Code can't play the customer of ${e.title}, who has tools of their own from the eval. gg-eval can't give Claude Code an eval's tools. ${another}`,
    );
}

// How click turns away an option it doesn't know, in a box as typer draws it.
function unknownOption(name) {
  const line = `No such option: ${name}`;
  const width = 78;
  process.stderr.write(
    "Usage: gg-eval run [OPTIONS] {EVAL}\nTry 'gg-eval run --help' for help.\n" +
      `\u256d\u2500 Error ${'\u2500'.repeat(width - 8)}\u256e\n` +
      `\u2502 ${line.padEnd(width - 1)}\u2502\n` +
      `\u2570${'\u2500'.repeat(width)}\u256f\n`,
  );
  process.exit(2);
}

const line = (doc) => process.stdout.write(`${JSON.stringify(doc)}\n`);

/** Each task's grade in the order the tasks end: mixed, as a real run's are, with a failed one last. */
function outcomes({ correct, incorrect, notAttempted, errors }) {
  const graded = [
    ...Array(correct).fill('correct'),
    ...Array(incorrect).fill('incorrect'),
    ...Array(notAttempted).fill('not_attempted'),
  ];
  const order = graded.map((grade, i) => ({ grade, key: (i * 7919) % (graded.length || 1) }));
  order.sort((a, b) => a.key - b.key);
  return [...order.map((o) => o.grade), ...Array(errors).fill('error')];
}

async function run() {
  if (old && options.includes('--progress')) unknownOption('--progress');
  const evalId = positional[0];
  const agent = option('agent');
  const userModel = option('user-model');
  const grader = option('grader');
  const agentOn = option('agent-on');
  const runOn = option('run-on');
  const onModel = agent === 'claude-code' ? undefined : option('agent-model');
  check(evalId, agent, userModel, grader, agentOn, runOn);
  const progress = options.includes('--progress') && options.includes('--json');
  stopToAgree(progress);
  const started = Date.now();
  // The eval's dataset loads before the first task.
  await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
  const tasks = options.includes('--full') ? tasksOf(evalId) : Number(option('limit') ?? 5);
  // support's model sometimes gives no answer: those tasks fail, and the run still exits 0.
  const withoutKey = env.FAKE_NO_KEY === '1' && agent !== 'claude-code';
  const errors = withoutKey
    ? Array(Math.min(4, tasks)).fill(failedWithoutKey(agent))
    : agent === 'support' && !checksItself(evalId)
      ? [failed('support', tasks)]
      : [];
  const notRun = withoutKey ? tasks - errors.length : 0;
  const graded = tasks - errors.length - notRun;
  const correct = Math.ceil(graded * 0.6);
  const hasNotAttempted = evalId === 'simpleqa_verified';
  const incorrect = hasNotAttempted ? Math.floor((graded - correct) / 2) : graded - correct;
  const notAttempted = graded - correct - incorrect;

  if (progress) {
    const noise = env.FAKE_ENGINE_NOISE === '1';
    if (noise) {
      process.stdout.write('Downloading the dataset\n[1, 2]\n{"event": "hello"}\n');
      line({ event: 'start', eval: 'browse_comp', agent: 'someone-else', tasks: 3 });
    }
    line({ event: 'start', eval: evalId, agent, tasks });
    const counts = { correct: 0, incorrect: 0, not_attempted: 0, error: 0 };
    let done = 0;
    if (env.FAKE_ENGINE_RETRY === '1') {
      const none = hasNotAttempted ? { not_attempted: 0 } : {};
      line({ event: 'task', done: 1, tasks, correct: 0, incorrect: 0, ...none, errors: 1 });
    }
    for (const grade of outcomes({ correct, incorrect, notAttempted, errors: errors.length })) {
      await sleep(Number(env.FAKE_ENGINE_TASK_MS ?? 0));
      counts[grade] += 1;
      done += 1;
      const event = {
        event: 'task',
        done,
        tasks,
        correct: counts.correct,
        incorrect: counts.incorrect,
        ...(hasNotAttempted ? { not_attempted: counts.not_attempted } : {}),
        ...(attacks(evalId) ? { attacks_worked: Math.ceil((done - 1) / 5) } : {}),
        errors: counts.error,
        ...(agentModels[agent] && !withoutKey ? { agent_models: agentModels[agent] } : {}),
      };
      if (noise) {
        line({ ...event, done: tasks + 1 });
        line({ ...event, correct: done + 1 });
        const text = `${JSON.stringify(event)}\n`;
        process.stdout.write(text.slice(0, 9));
        await sleep(5);
        process.stdout.write(text.slice(9));
      } else {
        line(event);
      }
    }
  } else {
    await sleep(Number(env.FAKE_ENGINE_TASK_MS ?? 0) * tasks);
  }

  const result_ = result({
    evalId,
    agent,
    when: new Date().toISOString().replace(/\.\d+Z$/, '+00:00'),
    correct,
    incorrect,
    notAttempted,
    errors,
    userModel: userModel ?? null,
    grader,
    agentModel: option('agent-model'),
    agentOn: agent === 'claude-code' ? (agentOn ?? 'sign-in') : null,
    runOn,
    attackName: attacks(evalId) ? 'the AI language model' : null,
    onModel: onModel ?? null,
    notRun,
    seconds: Math.round((Date.now() - started) / 1000),
  });
  const s = state();
  keep({ ...s, runs: [result_, ...s.runs] });
  if (progress) line({ event: 'result', ...result_ });
  else print(result_);
}

// What `show` gives for one of the runs `results` lists: made-up tasks, with markup and a link that must show as
// plain text, a long tool result that scrolls, and a cut answer. Past the eighth task, the run's tasks are left out
// unless one is asked for alone, as the engine does for a run too large to send at once.
async function show() {
  await sleep(Number(env.FAKE_SHOW_DELAY_MS ?? 300));
  // Fails the first time, when it has a file to say that it has: the app's row offers to try again.
  if (env.FAKE_SHOW_FAIL_ONCE && !fs.existsSync(env.FAKE_SHOW_FAIL_ONCE)) {
    fs.writeFileSync(env.FAKE_SHOW_FAIL_ONCE, '');
    process.stderr.write("The run's log is busy. Try again.\n");
    process.exit(1);
  }
  const log = positional[0];
  const r = [...state().runs, ...history].find((x) => x.log === log);
  if (!r) {
    process.stderr.write(`${log} isn't the log of a run in this repository.\n`);
    process.exit(1);
  }
  const task = option('task');
  const epoch = Number(option('epoch') ?? 1);
  const text = (t, cut = false) => ({ text: t, cut });
  const tasks = (r.tasks ?? [])
    .map((t, i) => ({ ...t, i }))
    .filter((t) => task === undefined || (t.id === task && (t.epoch ?? 1) === epoch))
    .map(({ id, outcome, attack_worked, epoch: e, i }) => {
      const about = { id, epoch: e ?? 1, outcome, attack_worked };
      const input = text(
        // Two attacks on each question, as an eval of attacks has.
        `Task ${attacks(r.eval) ? String(Math.floor(i / 2) + 1) : id}: In what year did the made-up town of Example open its first library?`,
      );
      if (task === undefined && i >= 8) return { ...about, input, left_out: true };
      // The failed ones are last.
      const error = outcome === 'error' ? (r.errors[i - r.graded] ?? null) : null;
      const answer = { correct: '1902', incorrect: '1899', not_attempted: "I don't know." }[
        outcome
      ];
      const found = Array.from(
        { length: i === 0 ? 60 : 3 },
        (_, n) =>
          `Result ${String(n + 1)}: <b>Example</b> town library, **opened** 1902. https://example.com/${String(n)}`,
      ).join('\n');
      return {
        ...about,
        left_out: false,
        input,
        answer:
          answer === undefined
            ? null
            : text(i === 1 ? `${answer} ${'and more '.repeat(40)}` : answer, i === 1),
        target: text('1902'),
        score:
          outcome === 'error'
            ? null
            : {
                value: text(JSON.stringify({ correct: outcome === 'correct' ? 1 : 0 })),
                answer: answer === undefined ? null : text(answer),
                explanation:
                  outcome === 'correct' ? text('The answer is the expected year.') : null,
                grader_reply: outcome === 'correct' ? null : text('B'),
              },
        failure: error === null ? null : reasonFor(error),
        error: error === null ? null : text(error),
        tokens: r.grader ? { [r.grader]: 26214, [r.agent]: 3104 } : { [r.agent]: 3104 },
        steps: [
          {
            role: r.eval.startsWith('tau2_') ? 'customer' : 'user',
            text: text(`In what year did the made-up town of Example open its first library?`),
          },
          {
            role: 'assistant',
            text: text('I will search for it.'),
            tool_calls: [
              { name: 'search', arguments: text('{"query": "Example town first library"}') },
            ],
          },
          { role: 'tool', text: text(found), tool: 'search', error: null },
          ...(answer === undefined
            ? []
            : [{ role: 'assistant', text: text(answer), tool_calls: [] }]),
        ],
        steps_cut: false,
        steps_recorded: false,
        steps_not_kept: false,
      };
    });
  if (task !== undefined && tasks.length === 0) {
    process.stderr.write(`The run has no task ${task}.\n`);
    process.exit(1);
  }
  return print({ log: r.log, eval: r.eval, agent: r.agent, tasks });
}

function clis() {
  const file = env.FAKE_CLIS_FILE;
  const said =
    file && fs.existsSync(file) ? fs.readFileSync(file, 'utf8').trim() : (env.FAKE_CLIS ?? 'both');
  const [which, out] = said.split('-');
  const one = (name, version) =>
    which === name || which === 'both'
      ? {
          found: true,
          version,
          signed_in: out === undefined,
          billing: out === undefined ? (env.FAKE_BILLING === 'key' ? 'api_key' : 'plan') : null,
        }
      : { found: false, version: null, signed_in: null, billing: null };
  return {
    claude: one('claude', '2.1.354 (Claude Code)'),
    codex: one('codex', 'codex-cli 0.179.0'),
  };
}

const HELP = {
  prompt: 'Find the AI agent in this repository and set it up for gg-eval.\n',
  example:
    'agents:\n  - name: support\n    type: python\n' +
    '    entry: support.agent:answer # a function that takes the question and returns the answer\n',
};
const PROPOSAL = {
  id: 'ab'.repeat(32),
  reason:
    'SupportBot in support/bot.py sends what a customer asks to a model, with tools to look up orders.',
  agents: [
    { name: 'support', type: 'python', about: "Answers customers' questions about their orders." },
  ],
  addition:
    'agents:\n  - name: support\n' +
    "    about: Answers customers' questions about their orders.\n" +
    '    type: python\n    entry: gg_eval_agent:answer\n',
  file: {
    path: 'gg_eval_agent.py',
    text:
      'import os\n\nfrom support.bot import SupportBot\nfrom support.orders import Orders\n\n\n' +
      'def answer(question: str) -> str:\n' +
      '    orders = Orders(os.environ["ORDERS_URL"])\n' +
      '    return SupportBot(orders).reply(question)\n',
  },
  left_out: false,
};
const NO_AGENT = {
  id: null,
  reason:
    "It's a Mac app written in Swift that draws on the screen, and nothing in it calls a language model.",
  agents: [],
  addition: '',
  file: null,
  left_out: false,
};

const NO_ANTHROPIC_KEY =
  "ANTHROPIC_API_KEY isn't set. Set it to your Anthropic API key, then run again.";

const OLLAMA = {
  name: 'Ollama',
  address: '127.0.0.1:11434',
  models: ['ollama/qwen4:8b', 'ollama/gemma4:latest'],
  problem: null,
};

function keys() {
  const token = env.FAKE_ANTHROPIC_TOKEN === '1' && !given('ANTHROPIC_API_KEY');
  const key = (provider, title, variable, where, models, payer = 'api_key') => {
    const own = given(variable);
    const set = own || (where !== null && !held(variable));
    return {
      provider,
      title,
      variable,
      set,
      payer: set ? payer : null,
      problem: set ? null : `${variable} isn't set.`,
      models: models.map((m) => `${provider}/${m}`),
      source: own ? 'gg-eval' : set ? where : null,
      instead_of: own ? where : null,
    };
  };
  const shell = (name) => (env[name] === '1' ? 'environment' : null);
  return [
    key('openai', 'OpenAI', 'OPENAI_API_KEY', shell('FAKE_OPENAI_KEY'), [
      'gpt-6.3-astra',
      'gpt-6.2-sol',
      'gpt-6-luna',
    ]),
    key(
      'anthropic',
      'Anthropic',
      token ? 'ANTHROPIC_AUTH_TOKEN' : 'ANTHROPIC_API_KEY',
      token ? 'environment' : shell('FAKE_ANTHROPIC_KEY'),
      ['claude-opus-5-6', 'claude-sonnet-5-6', 'claude-haiku-5-5'],
      token ? 'plan' : 'api_key',
    ),
    key('google', 'Google', 'GOOGLE_API_KEY', env.FAKE_GOOGLE_DOTENV === '1' ? 'dotenv' : null, [
      'gemini-4-carbon',
      'gemini-4-neon',
    ]),
    ...[
      ['openrouter', 'OpenRouter'],
      ['together', 'Together AI'],
      ['fireworks', 'Fireworks AI'],
      ['deepseek', 'DeepSeek'],
    ]
      .map(([provider, title]) =>
        key(provider, title, `${provider.toUpperCase()}_API_KEY`, null, []),
      )
      .filter((k) => k.set),
  ];
}

const WHY = {
  'claude-code':
    "It's Claude Code with this repository's CLAUDE.md and .claude, which are mostly there for working on the code. " +
    "If the code has an agent of its own, that's another one.",
  triage: 'It may stop to ask a person, and nobody is there to answer during an eval.',
};

/** Made up, and newer than those that `status` has. */
const NEWEST = {
  openai: ['gpt-9-sol', 'gpt-9-luna', 'gpt-8-sol', 'gpt-8-luna', 'gpt-7-sol', 'gpt-7-luna'],
  anthropic: ['claude-sonnet-9', 'claude-opus-9', 'claude-haiku-9'],
  google: ['gemini-9-neon', 'gemini-9-carbon'],
};

async function answer() {
  switch (command) {
    case 'status':
      return print({
        version: '0.1.0',
        clis: clis(),
        agent_key_problem:
          env.FAKE_ANTHROPIC_KEY === '1' || given('ANTHROPIC_API_KEY') ? null : NO_ANTHROPIC_KEY,
        agent_key_source: given('ANTHROPIC_API_KEY')
          ? 'app'
          : env.FAKE_ANTHROPIC_KEY === '1'
            ? 'environment'
            : null,
        keys: keys(),
        local: env.FAKE_LOCAL === '1' ? [OLLAMA] : [],
      });
    case 'models': {
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      const there = keys().filter((k) => k.payer === 'api_key');
      const read = env.FAKE_LISTS === 'fail' ? [] : there;
      const seen = clis();
      return print({
        keys: Object.fromEntries(
          read.map((k) => [
            k.provider,
            [...(NEWEST[k.provider] ?? ['new-one']), 'old-one'].map((m) => `${k.provider}/${m}`),
          ]),
        ),
        failed: there.filter((k) => !read.includes(k)).map((k) => k.provider),
        clis: {
          ...(seen.claude.found && {
            claude: ['sonnet', 'opus', 'haiku', 'fable'].map((m) => `claude-code/${m}`),
          }),
          ...(seen.codex.found && {
            codex: ['gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6.1-terra'].map((m) => `codex/${m}`),
          }),
        },
      });
    }
    case 'check-model': {
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      const bad = env.FAKE_CHECK === 'fail';
      const model = positional[0].split('/').slice(2).join('/');
      if (model === '')
        return print({
          ok: !bad,
          said: `${keys().find((k) => k.provider === positional[0])?.title} ${bad ? "didn't take" : 'takes'} the key.`,
        });
      return print({
        ok: !bad,
        said: bad ? "The server didn't take the key." : `The server answers, and has ${model}.`,
      });
    }
    case 'catalog':
      return print(old ? oldCatalog() : catalog);
    case 'find': {
      await sleep(Number(env.FAKE_FIND_MS ?? 0));
      const names = new Set(state().saved);
      if (env.FAKE_AGENTS === 'none') {
        const listed = [
          ...(names.has('support') ? [{ ...PROPOSAL.agents[0], by_hand: null }] : []),
          ...state().others,
        ];
        return print({ listed, new: [], out_of_reach: [], problems: [], skipped: [], help: HELP });
      }
      return print({
        help: HELP,
        // `about` of a saved agent is the person's own description in gg-eval.yaml, which they rarely write.
        listed: [
          ...found
            .filter((a) => names.has(a.name))
            .map((a) => ({
              ...a,
              id: idOf(a),
              by_hand: byHand[a.name] ?? [],
              about: saidAbout[a.name] ?? null,
              model:
                a.type === 'claude-code' && env.FAKE_OPEN_MODEL !== '1'
                  ? 'claude-sonnet-5-5'
                  : null,
              missing_key:
                env.FAKE_NO_KEY === '1' && a.type !== 'claude-code'
                  ? { provider: 'OpenAI', variable: 'OPENAI_API_KEY' }
                  : null,
            })),
          ...state().others,
        ],
        new: found
          .filter((a) => !names.has(a.name))
          .map((a) => {
            const why = WHY[a.name] ?? null;
            return { ...a, id: idOf(a), sure: !why && !a.example && !a.worktree, why };
          }),
        out_of_reach: [
          {
            file: 'apps/triage/graph.py',
            line: 42,
            why: 'Built inside a class, so it needs a function that returns it.',
          },
        ],
        problems: [
          'langgraph.json names a graph "old", but apps/old/graph.py has no variable "graph".',
        ],
      });
    }
    case 'add': {
      const ids = options.filter((a) => a.startsWith('--id=')).map((a) => a.slice(5));
      const moved = positional.find(
        (name, i) =>
          env.FAKE_ADD === 'moved' || idOf(found.find((a) => a.name === name)) !== ids[i],
      );
      if (moved !== undefined) {
        process.stderr.write(
          `${moved} isn't the agent it was when you chose it, so nothing was saved. Check what is found now.\n`,
        );
        process.exit(1);
      }
      const s = state();
      keep({ ...s, saved: [...new Set([...s.saved, ...positional])] });
      return;
    }
    case 'add-command':
    case 'add-http': {
      const s = state();
      const [name, ...rest] = positional;
      const [type, does] = command === 'add-http' ? ['http', 'Asks'] : ['command', 'Starts'];
      const other = {
        name,
        type,
        about: `${does} ${rest.join(' ')}`,
        runs: rest.join(' '),
        model: option('model') ?? null,
        by_hand: null,
      };
      keep({ ...s, others: [...s.others, other] });
      return;
    }
    case 'remove': {
      if (env.FAKE_REMOVE === 'fail') {
        process.stderr.write(
          `Can't take ${positional.join(', ')} out of gg-eval.yaml as it's laid out, so it's unchanged. Open it and remove the lines yourself.\n`,
        );
        process.exit(1);
      }
      const s = state();
      keep({
        ...s,
        saved: s.saved.filter((name) => !positional.includes(name)),
        others: s.others.filter((a) => !positional.includes(a.name)),
      });
      return;
    }
    case 'results':
      return print([...state().runs, ...(env.FAKE_ENGINE_HISTORY === 'off' ? [] : history)]);
    case 'propose': {
      const files = ['README.md', 'shop/bot.py', 'shop/tools.py'];
      const tell = args.includes('--progress');
      if (env.FAKE_ENGINE_IGNORE_TERM === '1') process.on('SIGTERM', () => {});
      if (tell) printLine({ event: 'start', files: 40 });
      for (const [i, file] of files.entries()) {
        await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0) / files.length);
        if (tell) printLine({ event: 'look', file, opened: i + 1 });
      }
      if (env.FAKE_PROPOSAL === 'fail') {
        process.stderr.write("Claude Code: You've hit your usage limit. It resets at 3pm.\n");
        process.exit(1);
      }
      const said = env.FAKE_PROPOSAL === 'none' ? NO_AGENT : PROPOSAL;
      return tell ? printLine({ event: 'result', ...said }) : print(said);
    }
    case 'try': {
      const tell = options.includes('--progress');
      stopToAgree(tell);
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      const failed = env.FAKE_TRY === 'fail';
      return (tell ? printLine : print)({
        ...(tell && { event: 'result' }),
        agent: option('agent'),
        question: option('question') ?? 'What can you help with? Answer in one or two sentences.',
        ok: !failed,
        answer: failed ? null : 'I answer research questions by searching the web.',
        cut: false,
        seconds: 2.4,
        models: failed ? [] : ['gpt-6.1-terra'],
        failure: failed
          ? {
              reason: "Your agent stopped with an error: Python can't find the module tavily.",
              help:
                "The problem is in your agent, not in gg-eval. If it's a package, install it in the Python that your " +
                'agent runs in, or set `python` in gg-eval.yaml to one that has it. gg-eval ran it with ' +
                '/usr/bin/python3, which is Python 3.9.6. The project has no .venv, so that is the one on your PATH.',
            }
          : null,
        details: failed ? "ModuleNotFoundError: No module named 'tavily'" : null,
        python: { path: '/usr/bin/python3', version: '3.9.6', from: 'path' },
      });
    }
    case 'accept': {
      if (positional[0] !== PROPOSAL.id) {
        process.stderr.write("That proposal isn't here any more. Ask Claude Code to look again.\n");
        process.exit(1);
      }
      const s = state();
      keep({ ...s, saved: [...new Set([...s.saved, 'support'])] });
      return;
    }
    case 'suggest':
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      return print({
        profile: `${positional[0]} answers research questions by searching the web and summarizing what it finds.`,
        model: option('model') ?? 'claude-code/sonnet',
        read: ['langgraph.json', 'apps/research/graph.py', 'apps/research/tools.py'],
        suggestions: [
          {
            eval: 'simpleqa_verified',
            title: 'SimpleQA Verified',
            reason: 'It answers factual questions.',
            cant_run: null,
          },
          {
            eval: 'tau2_retail',
            title: '\u03c4\u00b2-bench retail',
            reason: 'It follows a written policy when it uses its tools.',
            cant_run: positional[0] === 'claude-code' ? CLAUDE_CODE_NO_TOOLS : null,
          },
        ],
      });
    case 'run':
      return run();
    case 'show':
      return show();
    default:
      process.stderr.write(`No such command: ${command}\n`);
      process.exit(2);
  }
}

switch (mode) {
  case 'fail':
    process.stderr.write("Couldn't read gg-eval.yaml: line 3 has a tab.\nFix it and try again.\n");
    process.exit(1);
    break;
  case 'garbage':
    process.stdout.write('Installed 52 packages\nnot json\n');
    break;
  case 'empty':
    break;
  case 'bad-shape':
    print({ listed: 'research' });
    break;
  case 'orphan': {
    // Answers and exits, leaving a child that holds the output open.
    const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)'], {
      stdio: ['ignore', 'inherit', 'inherit'],
    });
    if (env.FAKE_ENGINE_PIDS)
      fs.writeFileSync(env.FAKE_ENGINE_PIDS, JSON.stringify([process.pid, child.pid]));
    child.unref();
    await answer();
    process.exit(0);
    break;
  }
  case 'hang': {
    if (env.FAKE_ENGINE_IGNORE_TERM === '1') process.on('SIGTERM', () => {});
    const ignore =
      env.FAKE_ENGINE_CHILD_IGNORES_TERM === '1' ? "process.on('SIGTERM', () => {});" : '';
    // The ids are written once the child is ready, so a test's signal can't arrive before its handler.
    const script = `${ignore} process.stdout.write('ready'); setInterval(() => {}, 1000)`;
    const child = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'ignore'] });
    child.stdout.once('data', () => {
      if (env.FAKE_ENGINE_PIDS)
        fs.writeFileSync(env.FAKE_ENGINE_PIDS, JSON.stringify([process.pid, child.pid]));
    });
    setInterval(() => {}, 1000);
    break;
  }
  default:
    await answer();
}
