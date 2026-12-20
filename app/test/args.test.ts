import { describe, expect, it } from 'vitest';
import { engineArgs, httpsUrl, InvalidArgument, plainName, taskCount } from '../src/main/args';

const repo = '/Users/me/code/my repo';

describe('engineArgs', () => {
  it('builds each command with names after --', () => {
    expect(engineArgs.status()).toEqual(['status', '--json']);
    expect(engineArgs.catalog()).toEqual(['catalog', '--json']);
    expect(engineArgs.find(repo)).toEqual(['find', `--repo=${repo}`, '--json']);
    expect(engineArgs.results(repo)).toEqual(['results', `--repo=${repo}`, '--json']);
    expect(engineArgs.add(repo, ['research', 'claude-code'])).toEqual([
      'add',
      `--repo=${repo}`,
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
  });

  it('runs a number of tasks or all of them', () => {
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 5)).toEqual([
      'run',
      '--agent=research',
      `--repo=${repo}`,
      '--limit=5',
      '--json',
      '--',
      'simpleqa_verified',
    ]);
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 'all')).toContain('--full');
    expect(engineArgs.run(repo, 'simpleqa_verified', 'research', 'all')).not.toContain('--limit=5');
  });

  it('keeps names that look like options where they stay names', () => {
    expect(engineArgs.run(repo, '--full', '-x', 5)).toEqual([
      'run',
      '--agent=-x',
      `--repo=${repo}`,
      '--limit=5',
      '--json',
      '--',
      '--full',
    ]);
    expect(engineArgs.add(repo, ['ok', '--repo=/etc']).slice(-3)).toEqual([
      '--',
      'ok',
      '--repo=/etc',
    ]);
    expect(engineArgs.suggest(repo, '--again', false)).toEqual([
      'suggest',
      `--repo=${repo}`,
      '--json',
      '--',
      '--again',
    ]);
  });

  it('refuses values of the wrong type', () => {
    expect(() => engineArgs.add(repo, 'research')).toThrow(InvalidArgument);
    expect(() => engineArgs.add(repo, [])).toThrow(InvalidArgument);
    expect(() => engineArgs.add(repo, [42])).toThrow(InvalidArgument);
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
