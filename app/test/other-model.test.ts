import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { engineArgs, InvalidArgument } from '../src/main/args';
import { parseRun } from '../src/main/parse';
import { sharedRun, shareHtml } from '../src/main/share';
import { agentModelGroups, canChangeModel, otherModelRow } from '../src/renderer/agent-model';
import { tokensPerTask } from '../src/renderer/evals';
import { modelsOf } from '../src/renderer/format';
import { agentsDiffer, namesOf, pairsOf, partnerOf } from '../src/renderer/history';
import { agentSetUpOn, NEW_DRAFT } from '../src/renderer/recent';
import { earlierTime } from '../src/renderer/time-left';
import type { RunResult, Status } from '../src/shared/api';
import { agentOnProblem, goingOn, otherModelText, shortModel } from '../src/shared/other-model';

vi.stubGlobal('window', { ggEval: {} });
const { ModelsSection } = await import('../src/renderer/ModelsSection');
const { RunCard } = await import('../src/renderer/RunCard');
const { Composer } = await import('../src/renderer/Composer');
const { ResultsView } = await import('../src/renderer/ResultsView');
const { AgentsView } = await import('../src/renderer/AgentsView');
const { CompareView } = await import('../src/renderer/CompareView');

const CLAUDE = 'anthropic/claude-sonnet-5-6';
const SAYS = 'Ran on claude-sonnet-5-6 instead of gpt-4.1, as far as gg-eval can see.';
const doc = {
  eval: 'simpleqa_verified',
  agent: 'research',
  when: '2026-12-28T10:00:00+00:00',
  scores: { correct: 3, incorrect: 2 },
  graded: 5,
  likely: [0.23, 0.88],
  grader_tokens: 100,
  agent_tokens: 50,
  eval_tasks: 1000,
  log: '/repo/.gg-eval/logs/other.eval',
  paid_by: { agent: 'api_key', grader: 'plan' },
};
const other = parseRun({
  ...doc,
  other_model: { model: CLAUDE, asked_for: ['gpt-4.1'], changed: ['temperature'] },
});
const own = (n: number): RunResult =>
  parseRun({ ...doc, when: `2026-12-2${String(n)}T10:00:00+00:00`, log: `/own-${String(n)}` });
const runs = [other, own(7), own(6)];

const status = {
  clis: {
    claude: { found: true, version: '2', signedIn: true, billing: 'plan' },
    codex: { found: false, version: null, signedIn: null, billing: null },
  },
  keys: [
    {
      provider: 'anthropic',
      title: 'Anthropic',
      variable: 'ANTHROPIC_API_KEY',
      set: true,
      models: [CLAUDE],
      payer: 'api_key',
      problem: null,
    },
  ],
  local: [],
  agentKeyProblem: null,
  agentKeyFrom: null,
} as unknown as Status;
const entry = {
  id: 'simpleqa_verified',
  title: 'SimpleQA Verified',
  tasks: 1000,
  kind: 'question',
  published: [],
  publishedGrader: null,
  publishedUserModel: null,
  couldLookAdversarial: null,
  cantRun: null,
};

const text = (html: string) =>
  html
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, ' ');
// biome-ignore lint/suspicious/noExplicitAny: each screen is given only what these tests are about.
const shown = (view: any, props: object) => renderToStaticMarkup(createElement(view, props));

describe('what is said of a run on another model', () => {
  it('names both models, and what was left out', () => {
    expect(otherModelText({ model: CLAUDE, askedFor: ['gpt-4.1'], changed: [] })).toBe(SAYS);
    expect(
      otherModelText({
        model: 'openai-api/my-box/llama',
        askedFor: ['gpt-4.1', 'gpt-4.1-mini'],
        changed: ['temperature', 'token limit', 'JSON mode'],
      }),
    ).toBe(
      'Ran on llama instead of gpt-4.1 and gpt-4.1-mini, as far as gg-eval can see. Not passed on to llama: temperature, token limit and JSON mode.',
    );
    expect(otherModelText({ model: 'openai/gpt-4.1', askedFor: ['gpt-4.1'], changed: [] })).toBe(
      'gg-eval asked gpt-4.1 for the agent.',
    );
  });

  it('says when nothing was asked of it, as every task had failed', () => {
    expect(otherModelText({ model: CLAUDE, askedFor: [], changed: [] })).toBe(
      'Put on claude-sonnet-5-6, but failed before asking it anything.',
    );
  });

  it('is the model that the run is shown with, while it goes on and after', () => {
    expect(modelsOf(other)).toEqual(['claude-sonnet-5-6']);
    const how = { agentOn: null, runOn: null, agentChecked: false, agentModel: CLAUDE };
    expect(agentSetUpOn({ type: 'langgraph', model: null }, how)).toBe('claude-sonnet-5-6');
    expect(text(shown(RunCard, { run: null, result: other, entry, openRepo: '/repo' }))).toMatch(
      // The space is where a long name may break.
      /research on claude-sonnet-5-6 .*Agent model anthropic\/ claude-sonnet-5-6 /,
    );
    // Two on different models, as one is on its own.
    expect(agentsDiffer(other, { ...own(7), agentModels: ['gpt-4.1'] })).toBe(true);
  });

  it('shortens a name to its model', () => {
    expect(
      ['ollama/qwen3:8b', 'openrouter/openai/gpt-4.1', 'openai-api/my-box/a/b', 'llama'].map(
        shortModel,
      ),
    ).toEqual(['qwen3:8b', 'openai/gpt-4.1', 'a/b', 'llama']);
  });
});

describe('the choice', () => {
  const run = (how: object) =>
    engineArgs.run('/repo', 'simpleqa_verified', 'research', 5, null, null, how);

  it('goes to the engine', () => {
    expect(run({ agentModel: CLAUDE })).toContain(`--agent-model=${CLAUDE}`);
    expect(run({ agentModel: null }).join(' ')).not.toContain('--agent-model');
  });

  it.each([
    'claude-code/claude-sonnet-5-6',
    'codex/gpt-6.1-terra',
    'openai/azure/gpt-4.1',
    'gg-agent/x',
    'a/b --full',
  ])('is never %s', (name) => {
    expect(agentOnProblem(name)).not.toBeNull();
    expect(() => run({ agentModel: name })).toThrow(InvalidArgument);
    expect(otherModelRow(name, status, null).problem).not.toBeNull();
  });

  it('is one with the model of a Claude Code agent, which is named without its provider', () => {
    expect(run({ agentModel: 'opus' })).toContain('--agent-model=opus');
    const how = { agentOn: null, runOn: null, agentChecked: false };
    expect(goingOn({ ...how, agentModel: 'opus' })).toBeNull();
    expect(goingOn({ ...how, agentModel: CLAUDE })).toBe(CLAUDE);
    const can = (type: string, model: string | null) => canChangeModel({ type, model });
    expect([can('langgraph', null), can('claude-code', null)]).toEqual([true, true]);
    expect(can('claude-code', 'claude-sonnet-5-5')).toBe(false);
    expect([can('command', null), can('http', null)]).toEqual([false, false]);
  });

  it('needs the key of the provider that it is put on', () => {
    const none = { ...status, keys: [{ ...status.keys[0], set: false }] } as Status;
    expect(otherModelRow(CLAUDE, none, null)).toMatchObject({
      pays: null,
      problem: 'It needs an Anthropic API key.',
    });
    expect(otherModelRow(CLAUDE, status, null).problem).toBeNull();
  });

  it('has its own model first, and none on a subscription', () => {
    const [first, ...rest] = agentModelGroups(status, null).flatMap((g) => g.choices);
    expect([first?.name, first?.value]).toEqual(['Its own', '']);
    expect(rest.map((c) => c.value)).toEqual([CLAUDE]);
    // With the models there are now, once the provider has said.
    const now = { keys: { anthropic: ['anthropic/claude-new'] }, failed: [], clis: {} };
    expect(agentModelGroups(status, null, now)[1]?.choices[0]?.value).toBe('anthropic/claude-new');
    // As the engine has it for every eval: a token of a plan's isn't a key.
    const [key] = status.keys;
    const plan = { ...status, keys: [{ ...key, payer: 'plan' }] } as Status;
    expect(agentModelGroups(plan, null).flatMap((g) => g.choices)[1]?.problem).toMatch(/plan/);
  });

  it('has the same button for any agent whose model can be chosen', () => {
    const none = () => {};
    const section = (type: string, agentModel: string | null = null) =>
      text(
        shown(ModelsSection, {
          entry,
          agent: { type, model: null },
          agentOn: type === 'claude-code' ? 'sign-in' : null,
          agentModel,
          grader: '',
          customer: '',
          status,
          runOn: null,
          onAgentModel: none,
        }).replace(/aria-label="([^"]*)"/g, '>$1<'),
      );
    expect(section('langgraph')).toMatch(/Chosen in its own code.*Change the agent's model/);
    expect(section('claude-code')).toMatch(/newest Sonnet.*Change the agent's model/);
    expect(section('claude-code')).not.toContain('Not the model in its code');
    expect(section('command')).not.toContain("Change the agent's model");
    expect(section('http')).not.toContain("Change the agent's model");
    expect(section('python', CLAUDE)).toMatch(
      /Agent claude-sonnet-5-6 on your Anthropic API key Not the model in its code\./,
    );
  });

  it('needs no key for the model in its code', () => {
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY' };
    const section = (agentModel: string | null) =>
      text(
        shown(ModelsSection, {
          entry,
          agent: { type: 'langgraph', model: null, missingKey },
          agentOn: null,
          agentModel,
          grader: '',
          customer: '',
          status,
          runOn: null,
          onAgentModel: () => {},
        }),
      );
    expect(section(null)).toMatch(/most likely fail\. Choose another model, or set OPENAI_API_KEY/);
    expect(section(CLAUDE)).not.toContain('OPENAI_API_KEY');
  });

  it.each(['constructor', '__proto__', 'toString'])('takes an agent named %s', (name) => {
    for (const type of ['langgraph', 'claude-code']) {
      const card = shown(Composer, {
        repo: '/repo',
        recent: [],
        agents: [{ name, type, model: null }],
        catalog: { ok: true, value: [{ ...entry, needs: [], licenses: ['MIT'] }] },
        choice: { agent: name, evalId: entry.id },
        draft: NEW_DRAFT,
        results: [],
        status: { ok: true, value: status },
      });
      expect(text(card)).toContain(name);
      expect(card).not.toContain('native code');
    }
  });

  it('goes by the runs on the same model for its tokens', () => {
    const card = (agentModel: string) =>
      text(
        shown(Composer, {
          repo: '/repo',
          recent: [],
          agents: [{ name: 'research', type: 'langgraph', model: null }],
          catalog: {
            ok: true,
            value: [{ ...entry, needs: [], licenses: ['MIT'] }],
          },
          choice: { agent: 'research', evalId: entry.id },
          draft: { ...NEW_DRAFT, agentModels: { research: agentModel } },
          results: [other],
          status: { ok: true, value: status },
        }),
      );
    expect(card(CLAUDE)).toContain('about 150');
    expect(card('')).not.toContain('Tokens for');
  });
});

describe('a run on another model', () => {
  it('is read from the engine, and is nothing for one on its own', () => {
    expect(other.otherModel).toEqual({
      model: CLAUDE,
      askedFor: ['gpt-4.1'],
      changed: ['temperature'],
    });
    expect('otherModel' in own(7)).toBe(false);
    expect(() => parseRun({ ...doc, other_model: { model: CLAUDE } })).toThrow();
  });

  it("stays out of the agent's own trend and estimates", () => {
    expect(pairsOf(runs).map((p) => [p.onModel, p.runs.length])).toEqual([
      [CLAUDE, 1],
      [null, 2],
    ]);
    expect(partnerOf([own(9), ...runs], '/own-9')).toBe('/own-7');
    expect(partnerOf(runs, other.log)).toBe('/own-7');
    const estimate = (from: RunResult[], onModel: string | null) =>
      tokensPerTask(from, 'simpleqa_verified', 'research', false, onModel)?.when;
    expect(estimate([other], null)).toBeUndefined();
    expect(estimate(runs, null)).toBe(own(7).when);
    expect(estimate(runs, CLAUDE)).toBe(other.when);
    expect(estimate(runs, 'openai/gpt-4.1')).toBeUndefined();
    const time = (onModel: string | null) =>
      earlierTime(
        runs.map((r) => ({ ...r, seconds: r === other ? 900 : 60 })),
        'simpleqa_verified',
        'research',
        5,
        onModel,
      )?.seconds;
    expect([time(null), time(CLAUDE), time('openai/gpt-4.1')]).toEqual([60, 900, undefined]);
    expect(namesOf(other, own(7))).toEqual([
      'research on claude-sonnet-5-6',
      'research on its own model',
    ]);
    const on = (model: string): RunResult => ({
      ...other,
      otherModel: { model, askedFor: ['gpt-4.1'], changed: [] },
    });
    expect(namesOf(on('openai-api/my-a/llama'), on('openai-api/my-b/llama'))).toEqual([
      'research on openai-api/my-a/llama',
      'research on openai-api/my-b/llama',
    ]);
  });

  it.each([
    ['its card', () => shown(RunCard, { run: null, result: other, entry, openRepo: '/repo' })],
    ['the results', () => shown(ResultsView, results({ at: 'list' }))],
    [
      'its history',
      () =>
        shown(
          ResultsView,
          results({ at: 'pair', agent: 'research', evalId: doc.eval, onModel: CLAUDE }),
        ),
    ],
    ['a comparison', () => shown(CompareView, { a: other, b: own(7), runs, entry })],
    ["its agent's page", () => shown(AgentsView, agents('research'))],
    [
      'a shared file',
      () =>
        shareHtml(sharedRun(other, null, null, '/repo', { repository: false })).replace(
          /&#39;/g,
          "'",
        ),
    ],
  ])('says so on %s', (_, html) => {
    expect(text(html())).toContain(SAYS);
  });

  it("leaves the agent's own history as it was", () => {
    const html = shown(ResultsView, results({ at: 'pair', agent: 'research', evalId: doc.eval }));
    expect(text(html)).not.toContain('instead of');
    expect(text(shown(AgentsView, agents(null, [other])))).toContain('No runs on its own model');
  });

  it.each([
    ['ollama/janes-llama', 'ft:gpt-4.1:acme::x', 'a local model', 'its own model'],
    ['openai-api/acme/gpt-4.1', 'gpt-4o-acme-internal', 'a local model', 'its own model'],
    [
      'openai/gpt-4.1-acme',
      'gpt-4.1-2025-13-14',
      'a model whose name is not shared',
      'its own model',
    ],
    ['openrouter/openai/gpt-4.1', 'gpt-4.1-2025-04-14', 'openai/gpt-4.1', 'gpt-4.1-2025-04-14'],
  ])('is shared without a name that can be private: %s for %s', (model, asked, on, own) => {
    const result: RunResult = { ...other, otherModel: { model, askedFor: [asked], changed: [] } };
    const html = shareHtml(sharedRun(result, null, null, '/repo', { repository: false }));
    expect(html).toContain(`Ran on ${on} instead of ${own}, as far as gg-eval can see.`);
    expect(html).not.toMatch(/jane|acme|2025-13/);
  });
});

describe('a run that failed', () => {
  const failed: RunResult = { ...other, graded: 0, errors: ['openai/x said no.'] };
  const card = (result: RunResult, more: object = {}) =>
    text(
      shown(RunCard, {
        ...{ run: null, result, entry, openRepo: '/repo', onAgain: () => {} },
        ...{ onModel: () => {}, ...more },
      }),
    );

  it('can be run again on another model', () => {
    expect(card(failed)).toMatch(/Run again on another model Run again /);
  });

  it('offers that only where it helps and can be done', () => {
    expect(card(other)).not.toContain('on another model');
    expect(card(failed, { onModel: null })).not.toContain('on another model');
  });
});

const results = (place: object) => ({
  repo: '/repo',
  results: { ok: true, value: runs },
  agents: ['research'],
  catalog: [entry],
  place,
  runCard: (result: RunResult) =>
    createElement(RunCard, { run: null, result, entry, openRepo: '/repo' } as never),
});

const agents = (open: string | null, value = runs) => ({
  repo: '/repo',
  found: {
    ok: true,
    value: {
      listed: [{ name: 'research', type: 'langgraph', about: null, model: null }],
      found: [],
      outOfReach: [],
      problems: [],
      skipped: [],
      help: null,
    },
  },
  results: value,
  resultsFailed: null,
  catalog: [entry],
  open,
});
