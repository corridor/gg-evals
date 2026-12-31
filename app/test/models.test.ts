import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import {
  agentChoices,
  agentModels,
  agentOnOr,
  agentRow,
  entered,
  firstChoice,
  graderOr,
  listsNote,
  type ModelGroup,
  modelGroups,
  modelRow,
  paidWords,
  readerOf,
  shownGroups,
} from '../src/renderer/models';
import type { CatalogEntry, CliStatus, MissingKey, ModelLists, Status } from '../src/shared/api';
import { withAdded } from '../src/shared/connect';

const PUBLISHED = 'openai/gpt-4.1-2025-04-14';
const IN: CliStatus = { found: true, version: '1', signedIn: true, billing: 'plan' };
const ABSENT: CliStatus = { found: false, version: null, signedIn: null, billing: null };
const key = (provider: string, title: string, variable: string, set: boolean) => ({
  provider,
  title,
  variable,
  set,
  payer: set ? ('api_key' as const) : null,
  problem: null,
  models: [`${provider}/one`, `${provider}/two`],
});
const status = (more: Partial<Status> = {}, openai = false): Status => ({
  version: '1',
  clis: { claude: IN, codex: ABSENT },
  agentKeyProblem: "ANTHROPIC_API_KEY isn't set.",
  keys: [
    key('openai', 'OpenAI', 'OPENAI_API_KEY', openai),
    key('anthropic', 'Anthropic', 'ANTHROPIC_API_KEY', false),
  ],
  local: [],
  ...more,
});
const OLLAMA = {
  name: 'Ollama',
  address: '127.0.0.1:11434',
  models: ['ollama/qwen4:8b', 'ollama/gemma4:latest'],
  problem: null,
};

describe("what can't be used", () => {
  const off = (groups: ModelGroup[]) =>
    groups.flatMap((g) => g.choices).filter((c) => c.problem !== null);

  it('says what to do about it, or what to choose instead', () => {
    const local = status({ local: [OLLAMA] });
    for (const on of [null, 'api-key', 'local'] as const) {
      for (const role of ['grader', 'customer'] as const)
        for (const c of off(modelGroups(role, PUBLISHED, local, on)))
          expect({ role, on, ...c }.fix).not.toBeNull();
      for (const c of agentChoices(local, on))
        if (c.problem !== null && !/Choose/.test(c.problem)) expect(c.fix).not.toBeNull();
    }
    const [customer] = off(modelGroups('customer with tools', null, local));
    expect(customer?.fix).toEqual({ instead: 'Choose one on an API key or on this computer.' });
  });
});

describe('readerOf', () => {
  const of = (more: Partial<Status>, openai = false) =>
    readerOf({ ok: true, value: status(more, openai) });
  const NO_CLIS = { clis: { claude: ABSENT, codex: ABSENT } };

  it('names the one that reads the agent, and who pays', () => {
    expect(of({})).toEqual({
      // The one that is said, and no fixed version that would be old one day.
      model: 'claude-code/sonnet',
      name: 'your Claude Code',
      uses: 'Uses your Claude plan.',
    });
    expect(of({ clis: { claude: ABSENT, codex: IN } })).toMatchObject({
      model: 'codex/gpt-6.1-terra',
      uses: 'Uses your ChatGPT plan.',
    });
    expect(of(NO_CLIS, true)).toMatchObject({
      model: 'openai/one',
      uses: 'Uses your OpenAI API key.',
    });
    expect(of({ ...NO_CLIS, local: [OLLAMA] })).toMatchObject({
      model: 'ollama/qwen4:8b',
      uses: 'Runs on this computer, at no cost.',
    });
  });

  it('is none while nothing is connected, and either CLI until that is known', () => {
    expect(of(NO_CLIS)).toBeNull();
    expect(readerOf(null)).toMatchObject({
      model: null,
      uses: 'Uses your Claude or ChatGPT plan.',
    });
  });
});

describe('modelRow', () => {
  it("is the engine's own choice of grader until one is named", () => {
    expect(modelRow('grader', '', status())).toEqual({
      name: 'claude-sonnet-5-5',
      pays: 'your Claude plan',
      problem: null,
      note: null,
    });
    const codex = status({ clis: { claude: { ...IN, signedIn: false }, codex: IN } });
    expect(modelRow('grader', '', codex).pays).toBe('your ChatGPT plan');
    const none = modelRow('grader', '', status({ clis: { claude: ABSENT, codex: ABSENT } }));
    expect(none.problem).toBe('No model is connected yet.');
    expect(modelRow('grader', '', null)).toEqual({
      name: 'Claude Code or Codex',
      pays: null,
      problem: null,
      note: null,
    });
  });

  it('says so when a CLI is signed in with an API key, or might be', () => {
    const billed = (billing: CliStatus['billing']) =>
      modelRow('grader', '', status({ clis: { claude: { ...IN, billing }, codex: ABSENT } })).pays;
    expect(billed('api_key')).toBe("Claude Code's own API key");
    expect(billed(null)).toBe("your Claude plan, if that's how you're signed in");
  });

  it('needs the key of the provider named', () => {
    expect(modelRow('grader', PUBLISHED, status({}, true))).toEqual({
      name: 'gpt-4.1-2025-04-14',
      pays: 'your OpenAI API key',
      problem: null,
      note: null,
    });
    // One that gg-eval doesn't know is the engine's to check.
    expect(modelRow('grader', 'mistral/large', status())).toEqual({
      name: 'large',
      pays: 'your API key for mistral',
      problem: null,
      note: null,
    });
    expect(modelRow('grader', 'openai-api/acme/m', status()).pays).toBe('your API key for acme');
  });

  it("holds back only a model that wasn't chosen when a key looks missing", () => {
    const said = "OPENAI_API_KEY isn't set.";
    const row = (name: string, chosen?: boolean) => modelRow('customer', name, status(), chosen);
    expect([row(PUBLISHED, false).problem, row(PUBLISHED, false).note]).toEqual([said, null]);
    // There are other ways to sign in, which the engine knows.
    expect([row(PUBLISHED).problem, row(PUBLISHED).note]).toEqual([null, said]);
    const azure = row('openai/azure/gpt-6.2-sol');
    expect([azure.pays, azure.problem, azure.note]).toEqual([
      'your account with azure',
      null,
      null,
    ]);
  });

  it('says why there is no key in the words of the engine', () => {
    const problem =
      "OPENAI_API_KEY isn't set. The .env has OPENAI_API_KEY next to OPENAI_BASE_URL.";
    const keys = status().keys.map((k) => (k.provider === 'openai' ? { ...k, problem } : k));
    expect(modelRow('grader', PUBLISHED, status({ keys })).note).toBe(problem);
    const choices = modelGroups('grader', 'x/y', status({ keys })).flatMap((g) => g.choices);
    expect(choices.find((c) => c.value === 'openai/')?.problem).toBe(problem);
  });

  it('says who pays by what is used, and not by what the provider is', () => {
    const [openai, anthropic] = status({}, true).keys;
    if (!openai || !anthropic) throw new Error('two expected');
    const token = {
      ...anthropic,
      set: true,
      variable: 'ANTHROPIC_AUTH_TOKEN',
      payer: 'plan' as const,
    };
    const other = { ...openai, payer: 'elsewhere' as const };
    const pays = (name: string) => modelRow('grader', name, status({ keys: [other, token] })).pays;
    expect(pays('anthropic/claude-sonnet-5-6')).toBe(
      'a token that may belong to a Claude plan (ANTHROPIC_AUTH_TOKEN)',
    );
    expect(pays(PUBLISHED)).toBe("a server other than OpenAI's own");
    const groups = modelGroups('grader', PUBLISHED, status({ keys: [other, token] }));
    const choice = groups.flatMap((g) => g.choices).find((c) => c.value === 'anthropic/one');
    expect(choice?.about).toMatch(/^on a token that may belong to a Claude plan/);
  });

  it('knows a model on this computer from one on another', () => {
    const here = status({ local: [OLLAMA] });
    const free = { pays: 'this computer, at no cost', problem: null, note: null };
    expect(modelRow('grader', 'ollama/qwen4:8b', here)).toEqual({ name: 'qwen4:8b', ...free });
    expect(modelRow('grader', 'ollama/gemma4', here)).toEqual({ name: 'gemma4', ...free });
    expect(modelRow('grader', 'ollama/llama9', here).problem).toMatch(/doesn't have llama9/);
    expect(modelRow('grader', 'ollama/glm-6:cloud', here).pays).toMatch(/Ollama's own servers/);
    expect(modelRow('grader', 'ollama/qwen4:8b', status()).problem).toBe("Ollama isn't running.");
    expect(modelRow('customer', 'openai-api/local-9000/org/m', status())).toEqual({
      name: 'org/m',
      ...free,
    });
    const elsewhere = status({ local: [{ ...OLLAMA, problem: 'Set to another computer.' }] });
    expect(modelRow('grader', 'ollama/qwen4:8b', elsewhere).pays).toBe('another server');
  });

  it("says what is wrong with a name that can't be used", () => {
    expect(modelRow('customer', 'codex/gpt-6.1-terra', status()).problem).toMatch(/of its own/);
    expect(modelRow('customer', '', status()).problem).not.toBeNull();
    expect(modelRow('grader', 'gpt', status()).problem).not.toBeNull();
  });
});

describe('agentRow', () => {
  const claude = { type: 'claude-code', model: 'claude-sonnet-5-5' };

  it('is on the sign-in or on the API key', () => {
    expect(agentRow(claude, 'sign-in', status())).toEqual({
      name: 'claude-sonnet-5-5',
      pays: 'your Claude plan',
      problem: null,
      note: null,
    });
    const on = (s: Status) => agentRow(claude, 'api-key', s);
    expect(on(status())).toEqual({
      name: 'claude-sonnet-5-5',
      pays: 'your Anthropic API key',
      problem: "ANTHROPIC_API_KEY isn't set.",
      note: null,
    });
    // Which of them, as the engine says.
    const from = (agentKeyFrom: Status['agentKeyFrom']) => {
      const s = status({ agentKeyProblem: null, agentKeyFrom });
      return [on(s).pays, agentChoices(s)[1]?.about];
    };
    expect(from('app')).toEqual([
      'your Anthropic API key, added in this app',
      'added in this app, billed for each token',
    ]);
    expect(from('shell')[0]).toBe('your Anthropic API key, from your shell');
    expect(from('dotenv')[0]).toBe('your Anthropic API key, from a .env file');
    // Which needs no sign-in, but does need Claude Code.
    const signedOut = { claude: { ...IN, signedIn: false }, codex: ABSENT };
    expect(on(status({ agentKeyProblem: null, clis: signedOut })).problem).toBeNull();
    const absent = { claude: ABSENT, codex: ABSENT };
    expect(on(status({ agentKeyProblem: null, clis: absent })).problem).toMatch(/isn't installed/);
  });

  it('is in its own code for any other agent', () => {
    for (const type of ['langgraph', 'python'])
      expect(agentRow({ type, model: null }, null, status()).name).toBe('Chosen in its own code');
  });

  it("shows the choices it can't have with the reason", () => {
    expect(agentChoices(status()).map((c) => [c.value, c.problem])).toEqual([
      ['sign-in', null],
      ['api-key', "ANTHROPIC_API_KEY isn't set."],
      ['local', "Anthropic doesn't support Claude Code with other companies' models."],
    ]);
  });
});

describe('modelGroups', () => {
  const shown = (groups: ModelGroup[]) =>
    groups.map((g) => [g.title, g.choices.map((c) => [c.value, c.problem === null])]);

  it('groups what can be used by who pays, and shows what cannot', () => {
    const groups = modelGroups('grader', PUBLISHED, status({ local: [OLLAMA] }, true));
    expect(shown(groups)).toEqual([
      [
        'Your subscription',
        [
          ['claude-code/claude-sonnet-5-5', true],
          ...['sonnet', 'opus', 'haiku', 'fable'].map((m) => [`claude-code/${m}`, true]),
          ['codex/gpt-6.1-terra', false],
        ],
      ],
      [
        'API key',
        [
          [PUBLISHED, true],
          ['openai/one', true],
          ['openai/two', true],
          ['anthropic/', false],
        ],
      ],
      [
        'This computer',
        [
          ['ollama/qwen4:8b', true],
          ['ollama/gemma4:latest', true],
        ],
      ],
    ]);
    const recommended = groups.flatMap((g) => g.choices).filter((c) => c.recommended);
    expect(recommended.map((c) => c.value)).toEqual([PUBLISHED]);
  });

  it('gives the reason for each that cannot be used now', () => {
    const groups = modelGroups('grader', PUBLISHED, status());
    const problems = groups.flatMap((g) => g.choices).map((c) => c.problem);
    expect(problems).toEqual([
      ...Array(5).fill(null),
      "Codex isn't installed.",
      "OPENAI_API_KEY isn't set.",
      "ANTHROPIC_API_KEY isn't set.",
    ]);
    expect(groups.at(-1)?.empty).toMatch(/^No local models found/);
    const locked = {
      name: 'Server on port 8000',
      address: '127.0.0.1:8000',
      models: [],
      problem: 'Its key.',
    };
    const local = [{ ...locked, needsKey: true as const }];
    expect(modelGroups('grader', PUBLISHED, status({ local })).at(-1)?.empty).toMatch(
      /^Server on port 8000 is running, but needs its API key/,
    );
  });

  it('puts a CLI that is signed in with an API key with the API keys', () => {
    const byKey = { claude: { ...IN, billing: 'api_key' as const }, codex: IN };
    const [subscription, keys] = modelGroups('grader', PUBLISHED, status({ clis: byKey }));
    expect(subscription?.choices.map((c) => c.value)).toEqual(['codex/gpt-6.1-terra']);
    expect(keys?.choices[0]?.value).toBe('claude-code/claude-sonnet-5-5');
  });

  it("offers Claude Code for a customer without tools, and never Codex, whose instructions can't be replaced", () => {
    const both = status({ clis: { claude: IN, codex: IN } });
    const plan = (role: 'customer' | 'customer with tools', s = both) =>
      modelGroups(role, PUBLISHED, s)[0]?.choices ?? [];
    const codex = (choices: ModelGroup['choices']) =>
      choices.filter((c) => c.value.startsWith('codex/')).map((c) => c.problem);
    const claude = plan('customer').filter((c) => c.value.startsWith('claude-code/'));
    expect(claude.length).toBeGreaterThan(1);
    expect(claude.every((c) => c.problem === null)).toBe(true);
    expect(claude[0]?.about).toBe('on your Claude plan, asked many times in each task');
    expect(claude.some((c) => c.recommended)).toBe(false);
    expect(codex(plan('customer'))).toEqual([expect.stringMatching(/its own instructions/)]);
    const tools = plan('customer with tools');
    expect(tools.map((c) => c.problem)).toEqual([
      expect.stringMatching(/this customer's tools/),
      expect.stringMatching(/its own instructions/),
    ]);
    // It is offered, and the published one stays the choice until the person picks it.
    expect(firstChoice('customer', PUBLISHED, both)?.value).toBe('claude-code/claude-sonnet-5-5');
    expect(firstChoice('customer with tools', PUBLISHED, both)).toBeNull();
  });

  it('never has a subscription play a customer where the eval could look adversarial', () => {
    const both = status({ clis: { claude: IN, codex: IN } });
    for (const on of ['api-key', 'local'] as const) {
      expect(firstChoice('customer', PUBLISHED, both, on)).toBeNull();
      const row = modelRow('customer', 'claude-code/claude-sonnet-5-5', both, true, on);
      expect(row.problem).toMatch(/never runs on/);
    }
  });
});

describe('the models there are now', () => {
  const many = Array.from({ length: 9 }, (_, i) => `openai/gpt-${String(9 - i)}`);
  const LISTS: ModelLists = {
    keys: { openai: many, anthropic: ['anthropic/claude-new'] },
    failed: [],
    clis: { claude: ['claude-code/opus'], codex: ['codex/gpt-9', 'codex/gpt-6.1-terra'] },
  };
  const both = status({ clis: { claude: IN, codex: IN } }, true);
  const names = (groups: ModelGroup[]) => groups.flatMap((g) => g.choices.map((c) => c.value));
  const groups = modelGroups('grader', null, both, null, LISTS);

  it("shows a few of a provider's own, the newest first, in place of those gg-eval knows", () => {
    expect(names(shownGroups(groups, '', 'x'))).toEqual([
      'claude-code/claude-sonnet-5-5',
      'claude-code/opus',
      'codex/gpt-6.1-terra',
      'codex/gpt-9',
      ...many.slice(0, 4),
      // Its key isn't set, whatever a list says.
      'anthropic/',
    ]);
  });

  it('keeps the one saved with a key, once, whatever the list has', () => {
    const own = (model: string) => {
      const added = {
        provider: 'openai',
        model,
        kept: 'saved' as const,
        revision: 1,
        problem: null,
      };
      const saved = withAdded(both, { saves: true, keys: [added], servers: [] });
      return names(modelGroups('grader', null, saved, null, LISTS)).filter((n) =>
        n.startsWith('openai/'),
      );
    };
    expect(own('openai/ft:mine')).toEqual(['openai/ft:mine', ...many]);
    // In sight too when the list has it far down.
    expect(own('openai/gpt-1')).toEqual(['openai/gpt-1', ...many.slice(0, 8)]);
  });

  it('keeps the one chosen in sight, and finds any other by its words', () => {
    expect(names(shownGroups(groups, '', 'openai/gpt-1'))).toContain('openai/gpt-1');
    expect(names(shownGroups(groups, 'OPENAI gpt-1', 'x'))).toEqual(['openai/gpt-1']);
    expect(names(shownGroups(groups, 'newest op', 'x'))).toEqual(['claude-code/opus']);
    expect(shownGroups(groups, 'nothing like it', 'x')).toEqual([]);
  });

  it('takes on Enter only what is meant', () => {
    const enter = (typed: string, isName: boolean) =>
      entered(
        typed,
        isName,
        shownGroups(groups, typed, '').flatMap((g) => g.choices),
      );
    expect(enter('openai/gpt-1', true)).toBe('openai/gpt-1');
    expect(enter('mistral/large', true)).toBe('mistral/large');
    expect(enter('gpt-1', false)).toBe('openai/gpt-1');
    // Part of others' names, several of them, a provider alone, and nothing.
    expect(enter('openai/gpt', true)).toBeNull();
    expect(enter('gpt', false)).toBeNull();
    expect(enter('anthropic', false)).toBeNull();
    expect(enter('zzz', false)).toBeNull();
  });

  it('keeps to those gg-eval knows for a key that is asked at another address', () => {
    const keys = both.keys.map((k) => (k.set ? { ...k, payer: 'elsewhere' as const } : k));
    const known = names(modelGroups('grader', null, { ...both, keys }, null, LISTS));
    expect(known).toContain('openai/one');
    expect(known).not.toContain('openai/gpt-9');
  });

  it('has one row for a CLI that cannot be used, with the reason', () => {
    const out = status({ clis: { claude: { ...IN, signedIn: false }, codex: ABSENT } });
    const [plans] = modelGroups('grader', null, out, null, LISTS);
    expect(plans?.choices.map((c) => c.problem)).toEqual([
      "Claude Code isn't signed in.",
      "Codex isn't installed.",
    ]);
  });

  it('says when a list is being read, and when it could not be', () => {
    const say = (lists: Parameters<typeof listsNote>[0], asking = false) =>
      listsNote(lists, asking, both);
    expect(say(null)).toBeNull();
    expect(say(null, true)).toMatch(/^Getting/);
    expect(say({ ok: true, value: LISTS })).toBeNull();
    expect(say({ ok: true, value: { ...LISTS, failed: ['openai'] } })).toBe(
      "Couldn't get the newest models from OpenAI. These may be out of date.",
    );
    expect(say({ ok: false, reason: 'engine', error: 'x' })).toMatch(/^Couldn't get/);
  });

  it('offers a Claude Code agent the newest of each kind, and finds an exact one', () => {
    const [group] = [{ title: 'Claude Code', choices: agentModels(LISTS), empty: null }];
    expect(names(shownGroups([group], '', ''))).toEqual(['sonnet', 'opus', 'haiku', 'fable']);
    expect(names(shownGroups([group], 'claude-new', ''))).toEqual(['claude-new']);
    const open = { type: 'claude-code', model: null };
    const row = (model: string | null, chosen: string | null) =>
      agentRow({ ...open, model }, 'sign-in', both, null, chosen).name;
    expect([row(null, null), row(null, 'opus')]).toEqual(['newest Sonnet', 'newest Opus']);
    expect(row('claude-sonnet-5-5', 'opus')).toBe('claude-sonnet-5-5');
  });
});

describe('an eval that could look adversarial', () => {
  const byKey = { claude: { ...IN, billing: 'api_key' as const }, codex: ABSENT };
  const all = status({ local: [OLLAMA], agentKeyProblem: null, clis: byKey }, true);
  const usable = (groups: ModelGroup[]) =>
    groups.flatMap((g) => g.choices.filter((c) => c.problem === null).map((c) => c.value));
  const row = (name: string, on: 'api-key' | 'local', s = all) =>
    modelRow('grader', name, s, true, on).problem;

  it('has no CLI to choose, whatever it says of its sign-in, and only this computer when run locally', () => {
    const local = ['ollama/qwen4:8b', 'ollama/gemma4:latest'];
    const paid = [PUBLISHED, 'openai/one', 'openai/two'];
    expect(usable(modelGroups('grader', PUBLISHED, all, 'api-key'))).toEqual([...paid, ...local]);
    expect(usable(modelGroups('grader', PUBLISHED, all, 'local'))).toEqual(local);
    expect(usable(modelGroups('customer', PUBLISHED, all, 'local'))).toEqual(local);
    for (const on of ['api-key', 'local'] as const)
      for (const name of ['codex/gpt-6.1-terra', 'claude-code/claude-sonnet-5-5'])
        expect(row(name, on)).toMatch(/sign-in may be a subscription/);
  });

  it("refuses what isn't on this computer when run locally", () => {
    expect(row(PUBLISHED, 'api-key')).toBeNull();
    expect(row(PUBLISHED, 'local')).toMatch(/doesn't run on this computer/);
    expect(row('ollama/glm-6:cloud', 'local')).toMatch(/doesn't run on this computer/);
    expect(row('ollama/qwen4:8b', 'local')).toBeNull();
    const elsewhere = { ...all, local: [{ ...OLLAMA, problem: 'Set to another computer.' }] };
    expect(row('ollama/gemma4', 'local', elsewhere)).toMatch(/doesn't run on this computer/);
  });

  it('refuses what can pass a subscription on, as the engine does', () => {
    const keys = all.keys.map((k) =>
      k.provider === 'openai'
        ? { ...k, payer: 'elsewhere' as const }
        : { ...k, set: true, variable: 'ANTHROPIC_AUTH_TOKEN', payer: 'plan' as const },
    );
    expect(row('openai/one', 'api-key', { ...all, keys })).toMatch(/an address other than/);
    expect(row('openai/azure/one', 'api-key', { ...all, keys })).toBeNull();
    expect(row('anthropic/one', 'api-key', { ...all, keys })).toMatch(
      /may belong to a Claude plan/,
    );
    for (const name of [
      'openai-api/local-8317/claude-opus-5-6',
      'openai-api/local-8317/openai/GPT-6.2-sol',
      'openai-api/acme/codex-max',
      'ollama/chatgpt-latest',
      'openai-api/local-8317/sonnet',
      'openai-api/local-8317/Opus-4.6',
      'ollama/haiku:latest',
      'openai-api/local-8317/openai/o4-mini',
    ])
      for (const on of ['api-key', 'local'] as const)
        expect(row(name, on)).toMatch(/may be a subscription behind a server/);
    for (const name of ['openai/gpt-oss-120b', 'org/marco-o1', 'opusculum', 'o1x'])
      expect(row(`openai-api/local-1234/${name}`, 'local')).toBeNull();
    // Inspect loads it itself, unless an address is set, which the engine sees.
    expect(row('vllm/org/claude-style', 'local')).toBeNull();
  });

  it('has the published grader when API keys are allowed, and else one to choose', () => {
    expect(graderOr('', PUBLISHED, 'api-key')).toBe(PUBLISHED);
    expect(graderOr('', PUBLISHED, 'local')).toBe('');
    expect(graderOr('', PUBLISHED, null)).toBe('');
    expect(graderOr('x/y', PUBLISHED, 'api-key')).toBe('x/y');
    expect(modelRow('grader', '', all, true, 'local').problem).toBe('Choose one.');
  });

  it('runs a Claude Code agent on an API key, and never locally or on its sign-in', () => {
    const claude = { type: 'claude-code', model: 'm' };
    expect([agentOnOr(undefined, null), agentOnOr('api-key', null)]).toEqual([
      'sign-in',
      'api-key',
    ]);
    // Also when its sign-in was chosen for another eval.
    expect(agentOnOr('sign-in', 'api-key')).toBe('api-key');
    expect(agentRow(claude, 'api-key', all, 'api-key').problem).toBeNull();
    expect(agentRow(claude, 'api-key', all, 'local').problem).toMatch(/this computer/);
    expect(agentChoices(all, 'api-key').map((c) => c.problem === null)).toEqual([
      false,
      true,
      false,
    ]);
    expect(agentChoices(all, 'local').every((c) => c.problem !== null)).toBe(true);
  });
});

describe('paidWords', () => {
  it('says who paid for a finished run', () => {
    expect(paidWords('plan', 'claude-code/x')).toBe('on your Claude plan');
    expect(paidWords('plan', 'codex/x')).toBe('on your ChatGPT plan');
    // As the screen has it before the run: gg-eval can't tell whose the token is.
    expect(paidWords('plan', 'anthropic/x')).toBe('on a token that may belong to a Claude plan');
    expect(paidWords('elsewhere', 'openai/x')).toBe('on another server');
    expect(paidWords('api_key', 'codex/x')).toBe("on Codex's own API key");
    expect(paidWords('api_key', PUBLISHED)).toBe('on an API key');
    expect(paidWords('local', 'ollama/x')).toBe('on this computer');
    expect(paidWords(null, PUBLISHED)).toBeNull();
  });
});

describe('the Models section', () => {
  let ModelsSection: typeof import('../src/renderer/ModelsSection').ModelsSection;
  let ModelChoices: typeof import('../src/renderer/ModelPicker').ModelChoices;
  let firstToFocus: typeof import('../src/renderer/ModelPicker').firstToFocus;
  beforeAll(async () => {
    (globalThis as { window?: unknown }).window = { ggEval: {} };
    ({ ModelsSection } = await import('../src/renderer/ModelsSection'));
    ({ ModelChoices, firstToFocus } = await import('../src/renderer/ModelPicker'));
  });
  const section = (
    entry: Partial<CatalogEntry>,
    agent: { type: string; model: string | null; missingKey?: MissingKey },
    more = {},
  ) =>
    renderToStaticMarkup(
      createElement(ModelsSection, {
        entry: {
          kind: 'question',
          publishedUserModel: null,
          publishedGrader: PUBLISHED,
          couldLookAdversarial: null,
          ...entry,
        },
        agent,
        agentOn: agent.type === 'claude-code' ? 'sign-in' : null,
        grader: '',
        customer: PUBLISHED,
        graderChosen: false,
        customerChosen: false,
        runOn: null,
        agentChecked: false,
        status: status(),
        ...more,
        onAgentOn: () => {},
        onGrader: () => {},
        onCustomer: () => {},
      } as never),
    );
  const parts = (html: string) => [...html.matchAll(/class="model-part">(\w+)</g)].map((m) => m[1]);

  it('has a row for each part that the eval has', () => {
    const python = { type: 'python', model: null };
    expect(parts(section({}, python))).toEqual(['Agent', 'Grader']);
    const tools = { kind: 'tools', publishedUserModel: PUBLISHED, publishedGrader: null };
    expect(parts(section(tools, python))).toEqual(['Agent', 'Customer']);
    expect(parts(section({ ...tools, publishedUserModel: null }, python))).toEqual(['Agent']);
  });

  it('says what the customer is and what can be done, where no model can play them', () => {
    const python = { type: 'python', model: null };
    const buttons = (html: string) =>
      [...html.matchAll(/class="text-button">([^<]+)</g)].map((m) => m[1]);
    const retail = { kind: 'tools', publishedUserModel: PUBLISHED, publishedGrader: null } as const;
    const telecom = { ...retail, customerHasTools: true };
    const more = { onAnother: () => {} };
    const plan = section(retail, python, more);
    expect(plan).toContain(
      'a model plays a customer who talks with your agent. You can use your own Claude Code, add an API key',
    );
    expect(buttons(plan)).toEqual([
      'Use Claude Code, claude-sonnet-5-5',
      'Add a key',
      'Choose another eval',
    ]);
    const tools = section(telecom, python, more);
    expect(tools).toContain(
      'a model plays a customer who talks with your agent. You can add an API key',
    );
    expect(buttons(tools)).toEqual(['Connect a model', 'Choose another eval']);
    const bare = { ...more, status: status({ clis: { claude: ABSENT, codex: IN } }) };
    expect(section(retail, python, bare)).toContain(
      'your agent. You can set up Claude Code, add an API',
    );
    // Nothing to explain once there is a model.
    const keyed = section(retail, python, { ...more, status: status({}, true) });
    expect(keyed).not.toContain('plays a customer');
  });

  it("says how Claude Code differs from the published results' customer", () => {
    const python = { type: 'python', model: null };
    const retail = { kind: 'tools', publishedUserModel: PUBLISHED, publishedGrader: null } as const;
    const by = (customer: string) =>
      section(retail, python, { customer, customerChosen: true, status: status({}, true) });
    expect(by('claude-code/claude-sonnet-5-5')).toContain('temperature of 0');
    expect(by('claude-code/claude-sonnet-5-5')).toContain('yours may not be comparable');
    expect(by('anthropic/claude-sonnet-4-5')).not.toContain('temperature');
    expect(by(PUBLISHED)).not.toContain('may not be comparable');
  });

  it("warns of a key that the agent's model needs and lacks", () => {
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY', model: null };
    const python = { type: 'python', model: null };
    const warns =
      'needs an OpenAI API key, and gg-eval didn&#x27;t find one. The run will most likely fail.';
    expect(section({}, { ...python, missingKey })).toContain(warns);
    expect(section({}, python)).not.toContain(warns);
    // Of an address, whose code gg-eval doesn't see.
    const address = { type: 'http', model: null };
    const sent = section(
      {},
      { ...address, missingKey: { provider: null, variable: 'BOT_ENTRY', model: null } },
    );
    expect(sent).toContain('can&#x27;t run without BOT_ENTRY');
    expect(sent).not.toContain('API key');
    // Beside what they are to confirm, for an eval that could look adversarial.
    const bait = { couldLookAdversarial: 'It has instructions planted in web pages.' };
    const both = section(bait, { ...python, missingKey }, { runOn: 'api-key', grader: PUBLISHED });
    expect(both).toContain(warns);
    expect(both).toContain('type="checkbox"');
  });

  it('offers a choice for the agent only when it is a Claude Code agent', () => {
    const change = 'Change the agent';
    expect(section({}, { type: 'claude-code', model: 'm' })).toContain(change);
    expect(section({}, { type: 'langgraph', model: null })).not.toContain(change);
  });

  it("has the agent's model to choose unless gg-eval.yaml names it", () => {
    const change = 'aria-label="Change the agent&#x27;s model"';
    const more = { onAgentModel: () => {} };
    const open = section({}, { type: 'claude-code', model: null }, more);
    expect(open).toContain(change);
    expect(open).toContain('newest Sonnet');
    const named = section({}, { type: 'claude-code', model: 'm' }, more);
    expect(named).not.toContain(change);
    expect(named).toContain('Set in gg-eval.yaml.');
    const python = section({}, { type: 'python', model: null }, more);
    expect(python).toContain(change);
    expect(python).toContain('Chosen in its own code');
  });

  it('opens at the model that is chosen, or else the first that can be', () => {
    const list = (...there: string[]) => ({
      querySelector: (what: string) => (there.includes(what) ? what : null),
    });
    const [chosen, open] = ['[aria-pressed="true"]', '[aria-pressed][aria-disabled="false"]'];
    expect(firstToFocus(list(open, chosen, 'input') as never)).toBe(chosen);
    expect(firstToFocus(list(open, 'input') as never)).toBe(open);
    expect(firstToFocus(list('input') as never)).toBe('input');
  });

  it('asks what an eval that could look adversarial runs on before anything else', () => {
    const bait = { couldLookAdversarial: 'It has instructions planted in web pages.' };
    const python = { type: 'python', model: null };
    const first = section(bait, python);
    expect(first).toContain('It has instructions planted in web pages.');
    expect(first).toContain('never runs on a Claude or');
    expect(first).not.toContain('checked=""');
    expect(parts(first)).toEqual([]);
    const chosen = section(bait, python, { runOn: 'api-key', grader: PUBLISHED });
    expect(parts(chosen)).toEqual(['Agent', 'Grader']);
    expect(chosen).toContain('A provider can still act on an API account.');
    expect(first).not.toContain('can still act');
    expect(chosen).toContain('use a Claude or ChatGPT subscription');
    expect(chosen.match(/type="checkbox"/g)).toHaveLength(1);
    const local = section(bait, python, { runOn: 'local' });
    expect(local).toContain('It uses only models on this computer');
    expect(chosen).not.toContain('only models on this computer');
    const claude = section(bait, { type: 'claude-code', model: 'm' }, { runOn: 'api-key' });
    expect(claude).not.toContain('type="checkbox"');
    expect(section({}, python)).not.toContain('type="radio"');
  });

  it("keeps what can't be used where it can be read, and picks nothing with it", () => {
    const html = renderToStaticMarkup(
      createElement(ModelChoices, {
        name: 'grader',
        groups: modelGroups('grader', PUBLISHED, status()),
        selected: 'claude-code/claude-sonnet-5-5',
        onPick: vi.fn(),
        onConnect: vi.fn(),
        check: () => null,
      }),
    );
    expect(html).toContain('OPENAI_API_KEY isn&#x27;t set.');
    expect(html.match(/aria-disabled="true"/g)).toHaveLength(3);
    expect(html.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(html).not.toContain(' disabled=""><span class="model-tick"');
    // Each says what to do about it.
    expect(html).toContain('aria-label="Set up Codex, to use Codex, ');
    expect(html.match(/>Add a key</g)).toHaveLength(2);
  });
});
