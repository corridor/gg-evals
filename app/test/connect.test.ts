// What the app says of what is connected, and what it offers with it.
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { connectedText, connections, localFound, lockedServers } from '../src/renderer/connect';
import { connectNeeded } from '../src/renderer/grader';
import {
  connectedAny,
  defaultGrader,
  firstChoice,
  modelGroups,
  modelRow,
} from '../src/renderer/models';
import type { CliStatus, KeyProvider, Status } from '../src/shared/api';
import { KEY_SERVICES, type OtherServer, serverId, withAdded } from '../src/shared/connect';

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
  added: { saves: true, keys: [], servers: [] },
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
  revision: 1,
  problem: null,
  ...more,
});
const only = {
  key: status({ keys: [key('openai', false), key('google', true)] }),
  local: status({ local: [OLLAMA] }),
  server: status({ added: { saves: true, keys: [], servers: [server()] } }),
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
      added: { saves: true, keys: [], servers: [broken] },
    });
    expect(said(s)).toBe('Connect a model');
    expect(connections(s)).toMatchObject([{ name: 'Gateway', problem: 'Unreadable.' }]);
  });
});

describe('the list of what is connected', () => {
  it('says where each came from, and lets only what the app added be changed', () => {
    const added = {
      saves: true,
      keys: [
        { provider: 'openai', model: null, kept: 'saved' as const, revision: 1, problem: null },
        {
          provider: 'deepseek',
          model: 'deepseek/chat',
          kept: 'session' as const,
          revision: 1,
          problem: null,
        },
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
      ANTHROPIC_AUTH_TOKEN: 'From your shell. It may belong to a Claude plan.',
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

describe('the answer to a check', () => {
  it('goes with what it was about: another key or server is another row', () => {
    const ids = (revision: number) =>
      connections(
        withAdded(status({ keys: [key('openai', true)] }), {
          saves: true,
          keys: [{ provider: 'openai', model: null, kept: 'saved', revision, problem: null }],
          servers: [server({ revision })],
        }),
      ).map((c) => c.id);
    expect(ids(1)).toEqual(ids(1));
    expect(ids(1).some((id) => ids(2).includes(id))).toBe(false);
    // The shell's own, once the one that was added is removed.
    expect(ids(1)).not.toContain(connections(status({ keys: [key('openai', true)] }))[0]?.id);
  });
});

describe('with only one kind of model connected', () => {
  it.each(Object.entries(only))('is never stuck: %s', (_kind, s) => {
    expect(connectedAny(s)).toBe(true);
    // The person chooses. Nothing that costs is chosen for them.
    expect(defaultGrader(s)).toBeNull();
    const row = modelRow('grader', '', s, false);
    expect(row.name).toBe('No grader yet');
    expect(row.problem).toMatch(/Choose a grader/);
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
      added: {
        saves: true,
        keys: [],
        servers: [server({ here: true, address: 'http://localhost:1/v1' })],
      },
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
    const named = {
      provider: 'openrouter',
      model: 'openrouter/a/b',
      kept: 'saved' as const,
      revision: 1,
    };
    const added = { saves: true, keys: [{ ...named, problem: null }], servers: [] };
    expect(firstChoice('grader', null, withAdded(s, added))?.value).toBe('openrouter/a/b');
  });
});

describe('a saved key that can no longer be read', () => {
  const problem = "gg-eval can't read this saved key any more.";
  const broken = (provider: string, ...keys: KeyProvider[]) =>
    withAdded(status({ clis: { claude: IN, codex: ABSENT }, keys }), {
      saves: true,
      keys: [{ provider, model: null, kept: 'saved', revision: 0, problem }],
      servers: [],
    });

  it("isn't stood in for by the shell's, whatever the engine says", () => {
    const s = broken('openai', key('openai', true), key('anthropic', false));
    expect(s.keys[0]).toMatchObject({ set: false, problem, from: null, payer: null });
    expect(connections(s).filter((c) => c.name === 'OpenAI API key')).toMatchObject([
      { problem, check: null, added: { kind: 'key', id: 'openai' } },
    ]);
    expect(connectedText({ ok: true, value: s })).toBe('Claude Code ready');
    // A model that the person named too: another account would pay.
    for (const chosen of [true, false])
      expect(modelRow('grader', PUBLISHED, s, chosen)).toMatchObject({ pays: null, problem });
    const groups = modelGroups('grader', PUBLISHED, s).flatMap((g) => g.choices);
    expect(groups.find((c) => c.value === PUBLISHED)?.problem).toBe(problem);
    expect(firstChoice('customer with tools', PUBLISHED, s)).toBeNull();
  });

  it('holds back a Claude Code agent that was to run on it, and a provider that is only listed with a key', () => {
    expect(broken('anthropic', key('anthropic', true)).agentKeyProblem).toBe(problem);
    expect(modelRow('grader', 'deepseek/chat', broken('deepseek')).problem).toBe(problem);
    expect(connections(broken('deepseek')).map((c) => c.name)).toContain('DeepSeek API key');
  });
});

describe('an eval that could look adversarial', () => {
  const problem = (on: 'api-key' | 'local', more: Partial<OtherServer>, model = 'llama-4') => {
    const s = server({ ...more, model: `openai-api/my-gateway/${model}` });
    return modelRow(
      'grader',
      s.model,
      status({ added: { saves: true, keys: [], servers: [s] } }),
      true,
      on,
    ).problem;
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

  it('takes none on a server that the person called by a subscription’s name', () => {
    const named = (name: string) => {
      const id = serverId(name) ?? '';
      const s = server({ id, name, here: true, model: `openai-api/${id}/default` });
      return modelRow(
        'grader',
        s.model,
        status({ added: { saves: true, keys: [], servers: [s] } }),
        true,
        'local',
      ).problem;
    };
    for (const name of [
      'Claude Max proxy',
      'ChatGPT gateway',
      'Codex',
      'GPT-6 box',
      'o3',
      'Opus server',
    ])
      expect(named(name), name).toMatch(/subscription/);
    for (const name of ['Box', 'GPT-OSS box', 'Opusculum', 'Work gateway'])
      expect(named(name), name).toBeNull();
    const own = modelRow(
      'grader',
      'ollama/my-claude',
      status({ local: [{ ...OLLAMA, models: ['ollama/my-claude'] }] }),
      true,
      'local',
    );
    expect(own.problem).toBeNull();
  });

  it('offers nothing on a sign-in', () => {
    const s = status({ clis: { claude: IN, codex: IN } });
    expect(firstChoice('grader', PUBLISHED, s, 'api-key')).toBeNull();
    expect(firstChoice('grader', PUBLISHED, only.key, 'local')).toBeNull();
  });
});

describe('what is found on this computer', () => {
  const locked = {
    ...{ name: 'Server on port 8000', address: '127.0.0.1:8000', models: [] },
    ...{ problem: 'It wants its API key.', needsKey: true as const },
  };
  const added = (address: string, more: Partial<OtherServer> = {}) => {
    const servers = [server({ address, here: true, ...more })];
    return lockedServers(status({ local: [locked], added: { saves: true, keys: [], servers } }));
  };

  it('has a server want its key until it was added with it', () => {
    expect(lockedServers(status({ local: [OLLAMA, locked] }))).toEqual([locked]);
    expect(added('http://127.0.0.1:8000/v1')).toEqual([]);
    expect(added('http://localhost:8000/v1')).toEqual([]);
    expect(added('http://127.0.0.1:8001/v1')).toEqual([locked]);
    expect(added('https://models.example.com:8000/v1', { here: false })).toEqual([locked]);
    expect(added('http://127.0.0.1:8000/v1/')).toEqual([]);
    // Another place on it, or one without a key that can be used.
    expect(added('http://127.0.0.1:8000/other/v1')).toEqual([locked]);
    expect(added('https://127.0.0.1:8000/v1')).toEqual([locked]);
    expect(added('http://127.0.0.1:8000/v1', { hasKey: false })).toEqual([locked]);
    expect(added('http://127.0.0.1:8000/v1', { problem: "It can't be read." })).toEqual([locked]);
  });

  it("doesn't say of one that wants its key that it has no model", () => {
    const empty = { ...OLLAMA, models: [] };
    expect(localFound(status({ local: [locked] }))).toBe('');
    expect(localFound(status())).toMatch(/^Start one of these/);
    expect(localFound(status({ local: [OLLAMA, locked] }))).toMatch(/^Found Ollama running/);
    expect(localFound(status({ local: [empty, locked] }))).toBe(
      'Ollama is running, but has no model that can grade yet.',
    );
  });
});
