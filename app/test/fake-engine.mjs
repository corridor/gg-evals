#!/usr/bin/env node
// A stand-in for `gg-eval` that answers the app's commands with fixed JSON. Used by the tests, and
// to try the app without the real engine: GG_EVAL_ENGINE="node test/fake-engine.mjs" npm start
//
// FAKE_ENGINE_MODE: ok (default), fail, garbage, empty, bad-shape, partial-run, hang, orphan
// FAKE_ENGINE_ARGV: a file to write the arguments it got to, as JSON
// FAKE_ENGINE_PIDS: with hang, a file to write its own and its child's process ids to
// FAKE_ENGINE_IGNORE_TERM=1: with hang, ignore SIGTERM so that only SIGKILL stops it
// FAKE_ENGINE_CHILD_IGNORES_TERM=1: with hang, the child it starts ignores SIGTERM
// FAKE_ENGINE_DELAY_MS: how long `run` and `suggest` take (default 0)
// FAKE_ENGINE_STATE: a file that remembers the agents `add` saved, so `find` lists them
// FAKE_GG_LOGIN=off: report gg-login as not running

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const args = process.argv.slice(2);
const env = process.env;
const mode = env.FAKE_ENGINE_MODE ?? 'ok';
if (env.FAKE_ENGINE_ARGV) fs.writeFileSync(env.FAKE_ENGINE_ARGV, JSON.stringify(args));

const dashdash = args.indexOf('--');
const options = dashdash === -1 ? args : args.slice(0, dashdash);
const positional = dashdash === -1 ? [] : args.slice(dashdash + 1);
const command = options[0];
const option = (name) => options.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3);
const repo = option('repo') ?? process.cwd();

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const print = (doc) => process.stdout.write(JSON.stringify(doc, null, 2) + '\n');

function saved() {
  try {
    return JSON.parse(fs.readFileSync(env.FAKE_ENGINE_STATE, 'utf8'));
  } catch {
    return [];
  }
}

const found = [
  { name: 'research', type: 'langgraph', about: 'langgraph.json: research' },
  { name: 'support', type: 'langgraph', about: 'apps/support/agent.py:graph' },
  { name: 'claude-code', type: 'claude-code', about: 'CLAUDE.md and .claude/' },
];

const catalog = [
  {
    id: 'simpleqa_verified',
    title: 'SimpleQA Verified',
    description: 'Short factual questions with one right answer. Tests whether an agent knows facts or says it does not know.',
    source: 'https://github.com/UKGovernmentBEIS/inspect_evals',
    tasks: 1000,
    kind: 'question',
    needs: ['web'],
    tags: ['facts', 'research'],
    licenses: ['MIT', 'CC-BY-4.0'],
    cant_run: null,
    published_grader: 'openai/gpt-4.1-2025-04-14',
    note: null,
  },
  {
    id: 'bfcl',
    title: 'Berkeley Function Calling',
    description: 'Calls to tools described in JSON. Tests whether an agent picks the right tool and arguments.',
    source: 'https://github.com/ShishirPatil/gorilla',
    tasks: 2000,
    kind: 'tools',
    needs: [],
    tags: ['tools'],
    licenses: ['Apache-2.0'],
    cant_run: null,
    published_grader: null,
    note: 'Graded by matching the calls, so no grader model is used.',
  },
  {
    id: 'swe_bench_verified',
    title: 'SWE-bench Verified',
    description: 'Real GitHub issues to fix in Python repositories. Tests whether an agent can change code so tests pass.',
    source: 'https://github.com/SWE-bench/SWE-bench',
    tasks: 500,
    kind: 'container',
    needs: ['docker'],
    tags: ['coding'],
    licenses: ['MIT'],
    cant_run: "Needs Docker containers, which gg-eval can't run yet.",
    published_grader: null,
    note: null,
  },
];

async function answer() {
  switch (command) {
    case 'status':
      return print({
        version: '0.1.0',
        gg_login: {
          running: env.FAKE_GG_LOGIN !== 'off',
          clis: env.FAKE_GG_LOGIN === 'off' ? [] : ['claude', 'codex'],
          start: 'curl -fsSL https://example.invalid/gg-login.js | node - start',
        },
      });
    case 'catalog':
      return print(catalog);
    case 'find': {
      const names = new Set(saved());
      return print({
        listed: found.filter((a) => names.has(a.name)),
        new: found.filter((a) => !names.has(a.name)),
        out_of_reach: [
          { file: 'apps/triage/graph.py', line: 42, why: 'Built inside a class, so it needs a function that returns it.' },
        ],
        problems: ['langgraph.json names a graph "old", but apps/old/graph.py has no variable "graph".'],
      });
    }
    case 'add':
      if (env.FAKE_ENGINE_STATE) {
        fs.writeFileSync(env.FAKE_ENGINE_STATE, JSON.stringify([...new Set([...saved(), ...positional])]));
      }
      return;
    case 'suggest':
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      return print({
        profile: `${positional[0]} answers research questions by searching the web and summarizing what it finds.`,
        model: 'claude-sonnet-5-5',
        read: ['langgraph.json', 'apps/research/graph.py', 'apps/research/tools.py'],
        suggestions: [
          { eval: 'simpleqa_verified', title: 'SimpleQA Verified', reason: 'It answers factual questions.', cant_run: null },
          {
            eval: 'swe_bench_verified',
            title: 'SWE-bench Verified',
            reason: 'It edits code in one of its tools.',
            cant_run: "Needs Docker containers, which gg-eval can't run yet.",
          },
        ],
      });
    case 'run': {
      await sleep(Number(env.FAKE_ENGINE_DELAY_MS ?? 0));
      const full = options.includes('--full');
      const graded = full ? 1000 : Number(option('limit') ?? 5);
      const correct = Math.ceil(graded * 0.6);
      const incorrect = Math.floor((graded - correct) / 2);
      return print({
        eval: positional[0],
        agent: option('agent'),
        scores: { correct, incorrect, not_attempted: graded - correct - incorrect },
        graded,
        errors: [],
        grader: 'gg-login/claude-sonnet-5-5',
        published_grader: 'openai/gpt-4.1-2025-04-14',
        note: 'Graded by another model than the published results, so the scores may differ a little.',
        agent_tokens: 12840,
        grader_tokens: 131072,
        full_run_tokens: full ? null : 28_782_400,
        eval_tasks: 1000,
        log: path.join(repo, '.gg-eval', 'logs', '2026-12-20T10-00-00_simpleqa-verified.eval'),
      });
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
  case 'partial-run':
    await answer();
    process.stderr.write('2 tasks failed and were not graded. The first: timeout\n');
    process.exit(1);
    break;
  case 'orphan': {
    // Answers and exits, leaving a child that holds the output open.
    const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)'], { stdio: ['ignore', 'inherit', 'inherit'] });
    if (env.FAKE_ENGINE_PIDS) fs.writeFileSync(env.FAKE_ENGINE_PIDS, JSON.stringify([process.pid, child.pid]));
    child.unref();
    await answer();
    process.exit(0);
    break;
  }
  case 'hang': {
    if (env.FAKE_ENGINE_IGNORE_TERM === '1') process.on('SIGTERM', () => {});
    const ignore = env.FAKE_ENGINE_CHILD_IGNORES_TERM === '1' ? "process.on('SIGTERM', () => {});" : '';
    // The ids are written once the child is ready, so a test's signal can't arrive before its handler.
    const script = `${ignore} process.stdout.write('ready'); setInterval(() => {}, 1000)`;
    const child = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'ignore'] });
    child.stdout.once('data', () => {
      if (env.FAKE_ENGINE_PIDS) fs.writeFileSync(env.FAKE_ENGINE_PIDS, JSON.stringify([process.pid, child.pid]));
    });
    setInterval(() => {}, 1000);
    break;
  }
  default:
    await answer();
}
