// What the app says of what is connected, and what it offers with it.
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { connectedText, connections } from '../src/renderer/connect';
import { connectNeeded } from '../src/renderer/grader';
import {
  connectedAny,
  defaultGrader,
  firstChoice,
  modelGroups,
  modelRow,
} from '../src/renderer/models';
import type { CliStatus, KeyProvider, Status } from '../src/shared/api';
import { KEY_SERVICES, type OtherServer, withAdded } from '../src/shared/connect';

const PUBLISHED = 'openai/gpt-4.1-2025-04-14';
const ABSENT: CliStatus = { found: false, version: null, signedIn: null, billing: null };
const IN: CliStatus = { found: true, version: '1', signedIn: true, billing: 'plan' };
const key = (provider: string, set: boolean, more: Partial<KeyProvider> = {}): KeyProvider => {
  const service = KEY_SERVICES.find((s) => s.provider === provider);
  return {
    provider,
    title: service?.title ?? provider,
    variable: service?.variable ?? '',
    set,
    payer: set ? 'api_key' : null,
    problem: set ? null : `${service?.variable ?? ''} isn't set.`,
    models: service?.suggests ? [`${provider}/one`, `${provider}/two`] : [],
    from: set ? 'shell' : null,
    insteadOf: null,
    ...more,
  };
};
const status = (more: Partial<Status> = {}): Status => ({
  version: '1',
  clis: { claude: ABSENT, codex: ABSENT },
  agentKeyProblem: null,
  keys: [key('openai', false), key('anthropic', false), key('google', false)],
  local: [],
  added: { keys: [], servers: [] },
  ...more,
});
const OLLAMA = {
  name: 'Ollama',
  address: '127.0.0.1:11434',
  models: ['ollama/qwen4:8b'],
  problem: null,
};
const server = (more: Partial<OtherServer> = {}): OtherServer => ({
  id: 'my-gateway',
  name: 'Gateway',
  address: 'https://models.example.com/v1',
  model: 'openai-api/my-gateway/llama-4',
  hasKey: true,
  here: false,
  kept: 'saved',
  problem: null,
  ...more,
});
const only = {
  key: status({ keys: [key('openai', false), key('google', true)] }),
  local: status({ local: [OLLAMA] }),
  server: status({ added: { keys: [], servers: [server()] } }),
};

const engine = (file: string) =>
  fs.readFileSync(path.join(import.meta.dirname, '../../engine/src/gg_eval', file), 'utf8');

describe('what the app and the engine both name', () => {
  it('has the providers that the engine takes a key for, and says which it suggests models of', () => {
    const from = engine('models.py');
    const list = from.slice(from.indexOf('KEY_PROVIDERS = ('), from.indexOf('ALWAYS_SHOWN'));
    const found = list
      .split('KeyProvider(')
      .slice(1)
      .map((part) => [...(part.match(/"[^"]+"/g) ?? [])].slice(0, 3).join(' '));
    expect(found).toEqual(KEY_SERVICES.map((s) => `"${s.provider}" "${s.title}" "${s.variable}"`));
    const suggested = [...list.matchAll(/models=\("(\w+)\//g)].map((m) => m[1]);
    expect(suggested).toEqual(KEY_SERVICES.filter((s) => s.suggests).map((s) => s.provider));
  });

  it('starts what is for gg-eval alone as the engine does', () => {
    const prefix = /^ONLY = "(.*)"$/m.exec(engine('dotenv_keys.py'))?.[1];
    const main = fs.readFileSync(
      path.join(import.meta.dirname, '../src/main/connections.ts'),
      'utf8',
    );
    expect(prefix).toBe('GG_EVAL_ONLY_');
    expect(main).toContain(`const ONLY = '${prefix ?? ''}';`);
  });
});

describe('the sidebar line', () => {
  const said = (s: Status) => connectedText({ ok: true, value: s });

  it('says what is ready, whatever kind it is', () => {
    expect(said(status())).toBe('Connect a model');
    expect(said(only.key)).toBe('Google key ready');
    expect(said(only.local)).toBe('Ollama ready');
    expect(said(only.server)).toBe('Gateway ready');
    const both = { claude: IN, codex: IN };
    expect(said(status({ clis: both }))).toBe('Claude Code and Codex');
    expect(said(status({ clis: both, local: [OLLAMA] }))).toBe('Claude Code, 2 more');
  });

  it("doesn't count what can't be used", () => {
    const claude = { ...IN, signedIn: false };
    const broken = server({ problem: 'Unreadable.' });
    const s = status({
      clis: { claude, codex: ABSENT },
      local: [{ ...OLLAMA, models: [] }],
      added: { keys: [], servers: [broken] },
    });
    expect(said(s)).toBe('Connect a model');
    expect(connections(s)).toMatchObject([{ name: 'Gateway', problem: 'Unreadable.' }]);
  });
});

describe('the list of what is connected', () => {
  it('says where each came from, and lets only what the app added be changed', () => {
    const added = {
      keys: [
        { provider: 'openai', model: null, kept: 'saved' as const, problem: null },
        { provider: 'deepseek', model: 'deepseek/chat', kept: 'session' as const, problem: null },
      ],
      servers: [server()],
    };
    const s = withAdded(
      status({
        clis: { claude: IN, codex: ABSENT },
        keys: [
          key('openai', true, { insteadOf: 'shell' }),
          key('anthropic', true, { variable: 'ANTHROPIC_AUTH_TOKEN', payer: 'plan' }),
          key('google', true, { from: 'dotenv' }),
          key('deepseek', true),
        ],
        local: [OLLAMA],
      }),
      added,
    );
    const list = connections(s);
    const about = Object.fromEntries(list.map((c) => [c.name, c.about]));
    expect(about).toEqual({
      'Claude Code': 'Found on this computer, on your Claude plan.',
      'OpenAI API key': 'Added in this app. Used instead of the one from your shell.',
      ANTHROPIC_AUTH_TOKEN: "From your shell. It can be a Claude plan's.",
      'Google API key': 'From a .env file, as GOOGLE_API_KEY.',
      'DeepSeek API key': 'Added in this app, and kept only until you close it.',
      Gateway: 'Added in this app. llama-4 at models.example.com, with a key.',
      Ollama: 'Found running at 127.0.0.1:11434, with 1 model.',
    });
    expect(list.filter((c) => c.added).map((c) => c.name)).toEqual([
      'OpenAI API key',
      'DeepSeek API key',
      'Gateway',
    ]);
    // A token that can be a plan's isn't sent anywhere to see.
    expect(list.find((c) => c.name === 'ANTHROPIC_AUTH_TOKEN')?.check).toBeNull();
  });
});

describe('with only one kind of model connected', () => {
  it.each(Object.entries(only))('is never stuck: %s', (_kind, s) => {
    expect(connectedAny(s)).toBe(true);
    // The person chooses. Nothing that costs is chosen for them.
    expect(defaultGrader(s)).toBeNull();
    const row = modelRow('grader', '', s, false);
    expect(row.name).toBe('No grader yet');
    expect(row.problem).toMatch(/Choose one/);
    for (const role of ['grader', 'customer'] as const) {
      const first = firstChoice(role, PUBLISHED, s);
      expect(first).not.toBeNull();
      expect(modelRow(role, first?.value ?? '', s).problem).toBeNull();
    }
    expect(connectNeeded(s, { any: true, clis: [] }, true)).toBe(false);
  });

  it('has each in the pickers, under who runs it', () => {
    const titles = (s: Status) =>
      modelGroups('grader', PUBLISHED, s)
        .filter((g) => g.choices.some((c) => c.problem === null))
        .map((g) => g.title);
    expect(titles(only.key)).toEqual(['API key']);
    expect(titles(only.local)).toEqual(['This computer']);
    expect(titles(only.server)).toEqual(['Other servers']);
    const here = status({
      added: { keys: [], servers: [server({ here: true, address: 'http://localhost:1/v1' })] },
    });
    expect(titles(here)).toEqual(['This computer']);
    expect(modelRow('grader', 'openai-api/my-gateway/llama-4', here)).toMatchObject({
      name: 'llama-4',
      pays: 'Gateway, on this computer',
    });
  });

  it('still needs the CLI that nothing else can take the place of', () => {
    expect(connectNeeded(only.key, { any: false, clis: ['claude'] }, false)).toBe(true);
    expect(connectNeeded(status(), { any: true, clis: [] }, true)).toBe(true);
    // A model that the person named is the engine's to judge.
    expect(connectNeeded(status(), null, false)).toBe(false);
  });

  it('asks for a name of a model where the provider has none to suggest', () => {
    const s = status({ keys: [key('openrouter', true)] });
    const [choice] = modelGroups('grader', null, s).flatMap((g) =>
      g.choices.filter((c) => c.problem === null),
    );
    expect(choice?.value).toBe('openrouter/');
    expect(firstChoice('grader', null, s)).toBeNull();
    const named = { provider: 'openrouter', model: 'openrouter/a/b', kept: 'saved' as const };
    const added = { keys: [{ ...named, problem: null }], servers: [] };
    expect(firstChoice('grader', null, withAdded(s, added))?.value).toBe('openrouter/a/b');
  });
});

describe('an eval that could look adversarial', () => {
  const problem = (on: 'api-key' | 'local', more: Partial<OtherServer>, model = 'llama-4') => {
    const s = server({ ...more, model: `openai-api/my-gateway/${model}` });
    return modelRow('grader', s.model, status({ added: { keys: [], servers: [s] } }), true, on)
      .problem;
  };

  it('takes another server for a local model only at an address of this computer', () => {
    expect(problem('local', { here: true })).toBeNull();
    expect(problem('local', { here: false })).toMatch(/doesn't run on this computer/);
    expect(problem('api-key', { here: false })).toBeNull();
  });

  it('takes none that has the name of a subscription’s model', () => {
    for (const here of [true, false])
      for (const on of ['api-key', 'local'] as const)
        expect(problem(on, { here }, 'claude-opus-5-6')).toMatch(/subscription/);
  });

  it('offers nothing on a sign-in', () => {
    const s = status({ clis: { claude: IN, codex: IN } });
    expect(firstChoice('grader', PUBLISHED, s, 'api-key')).toBeNull();
    expect(firstChoice('grader', PUBLISHED, only.key, 'local')).toBeNull();
  });
});
