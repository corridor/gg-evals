import { describe, expect, it } from 'vitest';
import {
  customerModel,
  engineArgs,
  httpsUrl,
  InvalidArgument,
  plainName,
  shareOptions,
  shareToken,
  taskCount,
  taskKey,
} from '../src/main/args';
import { RUN_HOW } from '../src/shared/api';

const repo = '/Users/me/code/my repo';

describe('engineArgs', () => {
  it('builds each command with names after --', () => {
    expect(engineArgs.status()).toEqual(['status', '--json']);
    expect(engineArgs.status(repo)).toEqual(['status', `--repo=${repo}`, '--json']);
    expect(engineArgs.catalog()).toEqual(['catalog', '--json']);
    expect(engineArgs.find(repo)).toEqual(['find', `--repo=${repo}`, '--json']);
    expect(engineArgs.results(repo)).toEqual(['results', `--repo=${repo}`, '--json']);
    const [a, b] = ['a'.repeat(64), 'b'.repeat(64)];
    const meant = [
      { name: 'research', id: a },
      { name: 'claude-code', id: b },
    ];
    expect(engineArgs.add(repo, meant)).toEqual([
      'add',
      `--repo=${repo}`,
      `--id=${a}`,
      `--id=${b}`,
      '--',
      'research',
      'claude-code',
    ]);
    expect(engineArgs.suggest(repo, 'research', false)).toEqual([
      'suggest',
      `--repo=${repo}`,
      '--json',
      '--',
      'research',
    ]);
    expect(engineArgs.suggest(repo, 'research', true)).toContain('--again');
    expect(engineArgs.propose(repo)).toEqual(['propose', `--repo=${repo}`, '--json', '--progress']);
    const id = 'ab'.repeat(32);
    expect(engineArgs.remove(repo, ['--repo=/etc'])).toEqual([
      'remove',
      `--repo=${repo}`,
      '--',
      '--repo=/etc',
    ]);
    expect(() => engineArgs.remove(repo, [])).toThrow(InvalidArgument);
    expect(engineArgs.accept(repo, id)).toEqual(['accept', `--repo=${repo}`, '--', id]);
    for (const bad of ['', 'x', '--repo=/etc', id.toUpperCase(), `${id}a`, null])
      expect(() => engineArgs.accept(repo, bad)).toThrow(/not a proposal/);
  });

  it('runs a number of tasks or all of them', () => {
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 5)).toEqual([
      'run',
      '--agent=research',
      `--repo=${repo}`,
      '--limit=5',
      '--json',
      '--progress',
      '--',
      'simpleqa_verified',
    ]);
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 'all')).toContain('--full');
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 'all')).not.toContain('--limit=5');
  });

  it('says that the person agreed only when the main process asked them', () => {
    const run = (agree?: string) =>
      engineArgs.run(repo, 'simpleqa_verified', 'bot', 5, null, null, null, agree);
    expect(run().join(' ')).not.toContain('--agree');
    const args = run('0'.repeat(32));
    expect(args.indexOf(`--agree=${'0'.repeat(32)}`)).toBeGreaterThan(0);
    expect(args.indexOf(`--agree=${'0'.repeat(32)}`)).toBeLessThan(args.indexOf('--'));
  });

  it('keeps names that look like options where they stay names', () => {
    expect(engineArgs.run(repo, '--full', '-x', 5)).toEqual([
      'run',
      '--agent=-x',
      `--repo=${repo}`,
      '--limit=5',
      '--json',
      '--progress',
      '--',
      '--full',
    ]);
    expect(
      engineArgs
        .add(
          repo,
          ['ok', '--repo=/etc'].map((name) => ({ name, id: 'a'.repeat(64) })),
        )
        .slice(-3),
    ).toEqual(['--', 'ok', '--repo=/etc']);
    expect(engineArgs.suggest(repo, '--again', false)).toEqual([
      'suggest',
      `--repo=${repo}`,
      '--json',
      '--',
      '--again',
    ]);
  });

  it('passes the customer model as one argument, and only when there is one', () => {
    const args = engineArgs.run(repo, 'tau2_retail', 'support', 5, 'openai/gpt-4.1-2025-04-14');
    expect(args).toContain('--user-model=openai/gpt-4.1-2025-04-14');
    expect(args.indexOf('--user-model=openai/gpt-4.1-2025-04-14')).toBeLessThan(args.indexOf('--'));
    expect(engineArgs.run(repo, 'tau2_retail', 'support', 5, null).join(' ')).not.toContain(
      'user-model',
    );
  });

  it.each([
    '',
    ' openai/gpt-4.1',
    'openai/gpt-4.1 --full',
    'gpt-4.1',
    '--grader=x/y',
    '-x/y',
    'openai/gpt;rm -rf',
    'openai/$(whoami)',
    'openai/gpt\n4',
    'claude-code/claude-sonnet-5-5',
    'gg-login/claude-sonnet-5-5',
    `openai/${'a'.repeat(200)}`,
  ])('refuses the customer model %j', (bad) => {
    expect(() => engineArgs.run(repo, 'tau2_retail', 'support', 5, bad)).toThrow(InvalidArgument);
  });

  it.each([
    'openai/gpt-4.1-2025-04-14',
    'anthropic/claude-sonnet-4-5',
    'openrouter/meta-llama/llama-3.1-70b-instruct',
    'bedrock/anthropic.claude-3-5-sonnet-20240620-v1:0',
    'vertex/gemini-2.5-pro@001',
  ])('takes the customer model %j', (model) => {
    expect(customerModel(model)).toBe(model);
  });

  it('passes the grader as one argument before the eval, and only when one is chosen', () => {
    const args = engineArgs.run(
      repo,
      'simpleqa_verified',
      'research',
      5,
      null,
      'openai/gpt-4.1-2025-04-14',
    );
    expect(args).toContain('--grader=openai/gpt-4.1-2025-04-14');
    expect(args.indexOf('--grader=openai/gpt-4.1-2025-04-14')).toBeLessThan(args.indexOf('--'));
    expect(
      engineArgs.run(repo, 'simpleqa_verified', 'research', 5, null, null).join(' '),
    ).not.toContain('grader');
    // As the engine names the person's own Codex.
    expect(
      engineArgs.run(repo, 'simpleqa_verified', 'research', 5, null, 'codex/gpt-6.1-terra'),
    ).toContain('--grader=codex/gpt-6.1-terra');
  });

  it.each([
    '',
    'gpt-4.1',
    'openai/',
    '/gpt-4.1',
    'openai/gpt-4.1 --full',
    '--user-model=x/y',
    'openai/$(whoami)',
    'openai/gpt\n4',
    'gg-agent/research',
    'gg-login/claude-sonnet-5-5',
    `openai/${'a'.repeat(200)}`,
    42,
  ])('refuses the grader %j', (bad) => {
    expect(() => engineArgs.run(repo, 'simpleqa_verified', 'research', 5, null, bad)).toThrow(
      InvalidArgument,
    );
  });

  it('has no way to agree to a folder unseen, whatever the window says', () => {
    const how = { ...RUN_HOW, folderAgreed: true, agreeFolder: true };
    const argv = engineArgs.run(repo, 'simpleqa_verified', 'claude', 5, null, null, how);
    expect(argv.filter((a) => a.startsWith('--agree'))).toEqual([]);
    expect(engineArgs.agreement(repo, '--json').slice(-2)).toEqual(['--', '--json']);
  });

  it('says what a run is to be kept to only when told, and takes nothing else', () => {
    const run = (how: unknown) =>
      engineArgs.run(repo, 'simpleqa_verified', 'claude', 5, null, null, how);
    expect(run({ agentOn: 'api-key' })).toContain('--agent-on=api-key');
    expect(run({ agentOn: null }).join(' ')).not.toContain('--agent-on');
    expect(run({ agentModel: 'claude-opus-5-6' })).toContain('--agent-model=claude-opus-5-6');
    expect(run({ agentModel: null }).join(' ')).not.toContain('--agent-model');
    expect(run(null)).toEqual(run({ agentOn: null }));
    const kept = run({ agentOn: null, runOn: 'local', agentChecked: true });
    expect(kept).toContain('--run-on=local');
    expect(kept).toContain('--agent-checked');
    for (const bad of [
      'api-key',
      { agentOn: 'plan' },
      { agentModel: 'claude-code/opus' },
      { agentModel: '--full' },
      { agentModel: 'opus & calc' },
      { agentModel: ['opus'] },
      { agentOn: ['api-key'] },
      { runOn: 'subscription' },
      { agentChecked: 'yes' },
      7,
    ])
      expect(() => run(bad)).toThrow(InvalidArgument);
  });

  it('refuses a grader for an eval with a customer, which the engine refuses too', () => {
    expect(() =>
      engineArgs.run(repo, 'tau2_retail', 'support', 5, 'openai/gpt-4.1', 'openai/gpt-4.1'),
    ).toThrow(/checks the work itself/);
  });

  it('refuses values of the wrong type', () => {
    expect(() => engineArgs.run(repo, 'tau2_retail', 'support', 5, 42)).toThrow(InvalidArgument);
    expect(() => engineArgs.add(repo, 'research')).toThrow(InvalidArgument);
    expect(() => engineArgs.add(repo, [])).toThrow(InvalidArgument);
    expect(() => engineArgs.add(repo, [42])).toThrow(InvalidArgument);
    // Without the id that says which agent the name meant, another one could be saved.
    for (const id of [undefined, null, '', '--repo=/etc', 'A'.repeat(64)])
      expect(() => engineArgs.add(repo, [{ name: 'research', id }])).toThrow(InvalidArgument);
    expect(() => engineArgs.suggest(repo, 'research', 'yes')).toThrow(InvalidArgument);
    expect(() => engineArgs.run(repo, { id: 'x' }, 'research', 5)).toThrow(InvalidArgument);
  });

  it('needs a full repository path', () => {
    expect(() => engineArgs.find('relative/path')).toThrow(InvalidArgument);
    expect(() => engineArgs.find('/tmp/a\u0000b')).toThrow(InvalidArgument);
  });
});

describe('plainName', () => {
  it.each(['', '   ', 'two\nlines', 'tab\tname', 'a'.repeat(201), null, 3, ['a']])(
    'refuses %j',
    (value) => {
      expect(() => plainName(value, 'agent')).toThrow(InvalidArgument);
    },
  );

  it.each([
    'research',
    'claude-code',
    'simpleqa_verified',
    'team/agent',
    'a.b:c',
    'my agent',
    '-x',
    ' padded ',
  ])('accepts %j', (value) => {
    expect(plainName(value, 'agent')).toBe(value);
  });
});

describe('taskCount', () => {
  it.each([1, 5, 1000, 'all'])('accepts %j', (value) => {
    expect(taskCount(value)).toBe(value);
  });

  it.each([0, -1, 1.5, Number.NaN, Infinity, '5', 'ALL', null, 2_000_000])(
    'refuses %j',
    (value) => {
      expect(() => taskCount(value)).toThrow(InvalidArgument);
    },
  );
});

describe('httpsUrl', () => {
  it('opens only https links', () => {
    expect(httpsUrl('https://docs.astral.sh/uv/')).toBe('https://docs.astral.sh/uv/');
    for (const bad of [
      'http://example.com',
      'file:///etc/passwd',
      'javascript:alert(1)',
      'not a url',
      7,
    ]) {
      expect(() => httpsUrl(bad)).toThrow(InvalidArgument);
    }
  });
});

describe('show', () => {
  const log = `${repo}/.gg-eval/logs/run.eval`;
  it("reads a run's log, or one task of it, with the log after --", () => {
    expect(engineArgs.show(repo, log, null)).toEqual([
      'show',
      `--repo=${repo}`,
      '--json',
      '--',
      log,
    ]);
    expect(engineArgs.show(repo, log, { id: '--x', epoch: 2 })).toEqual([
      'show',
      `--repo=${repo}`,
      '--json',
      '--task=--x',
      '--epoch=2',
      '--',
      log,
    ]);
  });

  it('takes a task only by a plain id and an epoch from 1', () => {
    expect(taskKey(undefined)).toBeNull();
    for (const bad of [
      'x',
      [],
      { id: '', epoch: 1 },
      { id: 'a\nb', epoch: 1 },
      { id: 'x'.repeat(1001), epoch: 1 },
      { id: 'x', epoch: 0 },
      { id: 'x', epoch: 1.5 },
      { id: 'x', epoch: 1, more: true },
    ])
      expect(() => taskKey(bad)).toThrow(InvalidArgument);
  });
});

describe('shareOptions', () => {
  it('takes only the choices the app has, each true or false', () => {
    expect(shareOptions({ repository: true })).toEqual({ repository: true });
    expect(shareOptions({ repository: false })).toEqual({ repository: false });
    for (const bad of [
      null,
      undefined,
      'x',
      [],
      {},
      { repository: 1 },
      { repository: true, more: false },
    ])
      expect(() => shareOptions(bad)).toThrow(InvalidArgument);
  });
});

describe('shareToken', () => {
  it('takes only a token as the main process makes them', () => {
    const token = `${'A'.repeat(30)}-_`;
    expect(shareToken(token)).toBe(token);
    for (const bad of [
      null,
      7,
      '',
      'A'.repeat(31),
      'A'.repeat(33),
      `${'A'.repeat(31)}/`,
      { token },
    ])
      expect(() => shareToken(bad)).toThrow(InvalidArgument);
  });
});

describe('trying an agent', () => {
  it('gives the engine the question as one value, or none for its own', () => {
    expect(engineArgs.tryAgent(repo, '-bot', '--repo=/etc\nWhy?')).toEqual([
      'try',
      '--agent=-bot',
      `--repo=${repo}`,
      '--question=--repo=/etc\nWhy?',
      '--json',
      '--progress',
    ]);
    expect(engineArgs.tryAgent(repo, 'bot', '  ')).toEqual([
      'try',
      '--agent=bot',
      `--repo=${repo}`,
      '--json',
      '--progress',
    ]);
  });

  it.each([[null], [7], ['a\u0000b'], ['x'.repeat(10_001)]])('refuses the question %j', (asked) => {
    expect(() => engineArgs.tryAgent(repo, 'bot', asked)).toThrow(InvalidArgument);
  });
});
