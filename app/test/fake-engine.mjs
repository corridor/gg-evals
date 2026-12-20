#!/usr/bin/env node
// A stand-in for `gg-eval` that answers the app's commands with fixed JSON. Used by the tests, and
// to try the app without the real engine: GG_EVAL_ENGINE="node test/fake-engine.mjs" npm start
//
// FAKE_ENGINE_MODE: ok (default), fail, garbage, empty, bad-shape, hang, orphan
// FAKE_ENGINE_ARGV: a file to write the arguments it got to, as JSON
// FAKE_ENGINE_LOG: a file to add a line to, with the arguments as JSON, each time it starts
// FAKE_ENGINE_PIDS: with hang, a file to write its own and its child's process ids to
// FAKE_ENGINE_IGNORE_TERM=1: with hang, ignore SIGTERM so that only SIGKILL stops it
// FAKE_ENGINE_CHILD_IGNORES_TERM=1: with hang, the child it starts ignores SIGTERM
// FAKE_ENGINE_DELAY_MS: how long `run` and `suggest` take (default 0)
// FAKE_ENGINE_STATE: a file that remembers the agents `add` saved and the runs `run` made
// FAKE_GG_LOGIN=off: report gg-login as not running
// FAKE_ENGINE_HISTORY=off: list no runs from before this session

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
const env = process.env;
const mode = env.FAKE_ENGINE_MODE ?? 'ok';
if (env.FAKE_ENGINE_ARGV) fs.writeFileSync(env.FAKE_ENGINE_ARGV, JSON.stringify(args));
if (env.FAKE_ENGINE_LOG) fs.appendFileSync(env.FAKE_ENGINE_LOG, `${JSON.stringify(args)}\n`);

const dashdash = args.indexOf('--');
const options = dashdash === -1 ? args : args.slice(0, dashdash);
const positional = dashdash === -1 ? [] : args.slice(dashdash + 1);
const command = options[0];
const option = (name) => options.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3);
const repo = option('repo') ?? process.cwd();

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const print = (doc) => process.stdout.write(`${JSON.stringify(doc, null, 2)}\n`);

function state() {
  try {
    const s = JSON.parse(fs.readFileSync(env.FAKE_ENGINE_STATE, 'utf8'));
    return { saved: s.saved ?? [], runs: s.runs ?? [] };
  } catch {
    return { saved: [], runs: [] };
  }
}

function keep(next) {
  if (env.FAKE_ENGINE_STATE) fs.writeFileSync(env.FAKE_ENGINE_STATE, JSON.stringify(next));
}

const found = [
  { name: 'research', type: 'langgraph', about: 'LangGraph, research in langgraph.json' },
  { name: 'support', type: 'langgraph', about: 'Deep Agents, agent in apps/support/agent.py' },
  { name: 'claude-code', type: 'claude-code', about: 'Claude Code, on claude-sonnet-5-5' },
];

const saidAbout = { research: 'Answers research questions from the web, with sources.' };

// Four entries as the real catalog has them.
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
    note: 'SimpleQA Verified is meant for agents without web search. With it, the questions are easy and the score says little.',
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
    note: 'BrowseComp is meant for agents that can browse the web. Without that, expect a low score. In the paper GPT-4o got 0.6% and o1 got 9.9%.',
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
    note: null,
    licenses: ['MIT'],
    cant_run: "gg-eval can't run it yet",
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
    note: null,
    licenses: ['Apache-2.0'],
    cant_run: "gg-eval can't run it yet",
  },
];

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

const tasksOf = (evalId) => catalog.find((e) => e.id === evalId)?.tasks ?? 1000;

// Tokens an agent reports for each task. Python agents and LangGraph agents whose models don't say report none.
const agentTokens = { research: 2568, 'claude-code': 3104 };

function result({ evalId, agent, when, correct, incorrect, notAttempted = 0, errors = [] }) {
  // Only SimpleQA Verified lets an agent decline to answer.
  const hasNotAttempted = evalId === 'simpleqa_verified';
  const graded = correct + incorrect + (hasNotAttempted ? notAttempted : 0);
  const perTask = agentTokens[agent];
  const agent_tokens = perTask === undefined ? null : perTask * graded;
  const grader_tokens = 26214 * graded;
  const eval_tasks = tasksOf(evalId);
  return {
    eval: evalId,
    agent,
    when,
    scores: hasNotAttempted
      ? { correct, incorrect, not_attempted: notAttempted }
      : { correct, incorrect },
    graded,
    likely: likely(correct, graded),
    errors,
    grader: 'gg-login/claude-sonnet-5-5',
    published_grader: 'openai/gpt-4.1-2025-04-14',
    note: catalog.find((e) => e.id === evalId)?.note ?? null,
    agent_tokens,
    grader_tokens,
    // As the engine works it out: nothing to go by when tasks failed, none were graded, or all of them were.
    full_run_tokens:
      errors.length || !(graded > 0 && graded < eval_tasks)
        ? null
        : Math.round(((grader_tokens + (agent_tokens ?? 0)) / graded) * eval_tasks),
    eval_tasks,
    log: path.join(
      repo,
      '.gg-eval',
      'logs',
      `${when.replaceAll(':', '-')}_${evalId.replaceAll('_', '-')}.eval`,
    ),
  };
}

const failed = (agent, n) =>
  `AgentError('${agent} failed: the model returned no answer for task ${String(n)}')`;

// Runs from before this session, newest first.
const history = [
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
  }),
];

async function answer() {
  switch (command) {
    case 'status':
      return print({
        version: '0.1.0',
        gg_login: {
          running: env.FAKE_GG_LOGIN !== 'off',
          clis: env.FAKE_GG_LOGIN === 'off' ? [] : ['claude', 'codex'],
          start:
            'curl -fsSL https://ggskills.genguardx.ai/gg-login.mjs | node --input-type=module -',
        },
      });
    case 'catalog':
      return print(catalog);
    case 'find': {
      const names = new Set(state().saved);
      return print({
        // `about` of a saved agent is the person's own description in gg-eval.yaml, which they rarely write.
        listed: found
          .filter((a) => names.has(a.name))
          .map((a) => ({ ...a, about: saidAbout[a.name] ?? null })),
        new: found.filter((a) => !names.has(a.name)),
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
      const s = state();
      keep({ ...s, saved: [...new Set([...s.saved, ...positional])] });
      return;
    }
    case 'results':
      return print([...state().runs, ...(env.FAKE_ENGINE_HISTORY === 'off' ? [] : history)]);
    case 'suggest':
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      return print({
        profile: `${positional[0]} answers research questions by searching the web and summarizing what it finds.`,
        model: 'gg-login/claude-sonnet-5-5',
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
            cant_run: "gg-eval can't run it yet",
          },
        ],
      });
    case 'run': {
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      const tasks = options.includes('--full')
        ? tasksOf(positional[0])
        : Number(option('limit') ?? 5);
      // support's model sometimes gives no answer: those tasks fail, and the run still exits 0.
      const errors = option('agent') === 'support' ? [failed('support', tasks)] : [];
      const graded = tasks - errors.length;
      const correct = Math.ceil(graded * 0.6);
      const incorrect =
        positional[0] === 'simpleqa_verified'
          ? Math.floor((graded - correct) / 2)
          : graded - correct;
      const run = result({
        evalId: positional[0],
        agent: option('agent'),
        when: new Date().toISOString().replace(/\.\d+Z$/, '+00:00'),
        correct,
        incorrect,
        notAttempted: graded - correct - incorrect,
        errors,
      });
      const s = state();
      keep({ ...s, runs: [run, ...s.runs] });
      return print(run);
    }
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
