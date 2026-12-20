import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  type EngineSetup,
  findUv,
  resolveEngine,
  splitCommand,
  UvMissing,
  widenPath,
} from '../src/main/engine-command';

function setup(overrides: Partial<EngineSetup> = {}): EngineSetup {
  return {
    env: { PATH: '/usr/bin:/bin' },
    packaged: false,
    appPath: '/src/gg-evals/app',
    resourcesPath: '/Applications/gg-eval.app/Contents/Resources',
    dataPath: '/Users/me/Library/Application Support/gg-eval',
    platform: 'darwin',
    home: '/Users/me',
    isExecutable: () => false,
    ...overrides,
  };
}

describe('splitCommand', () => {
  it('splits on spaces and groups quotes, without a shell', () => {
    expect(splitCommand('node test/fake-engine.mjs')).toEqual(['node', 'test/fake-engine.mjs']);
    expect(splitCommand('  uv   run  gg-eval ')).toEqual(['uv', 'run', 'gg-eval']);
    expect(splitCommand(`"/path with space/uv" run 'a b' ""`)).toEqual([
      '/path with space/uv',
      'run',
      'a b',
      '',
    ]);
    expect(splitCommand('echo $(whoami); rm -rf ~')).toEqual([
      'echo',
      '$(whoami);',
      'rm',
      '-rf',
      '~',
    ]);
    expect(splitCommand('C:\\tools\\gg-eval.exe')).toEqual(['C:\\tools\\gg-eval.exe']);
  });

  it('refuses an unclosed quote', () => {
    expect(() => splitCommand('node "fake.mjs')).toThrow(/unclosed/);
  });
});

describe('resolveEngine', () => {
  it('uses GG_EVAL_ENGINE first', () => {
    const cmd = resolveEngine(
      setup({ env: { PATH: '/usr/bin', GG_EVAL_ENGINE: 'node "my engine.mjs"' } }),
    );
    expect(cmd.file).toBe('node');
    expect(cmd.args).toEqual(['my engine.mjs']);
    expect(cmd.viaUv).toBe(false);
  });

  it('ignores GG_EVAL_ENGINE in a packaged app', () => {
    const cmd = resolveEngine(
      setup({
        packaged: true,
        env: { PATH: '/usr/bin', GG_EVAL_ENGINE: '/tmp/evil' },
        isExecutable: (f) => f === '/usr/bin/uv',
      }),
    );
    expect(cmd.file).toBe('/usr/bin/uv');
    expect(cmd.viaUv).toBe(true);
  });

  it('runs the repository engine with uv in development', () => {
    const cmd = resolveEngine(setup({ isExecutable: (f) => f === '/opt/homebrew/bin/uv' }));
    expect(cmd.file).toBe('/opt/homebrew/bin/uv');
    expect(cmd.args).toEqual(['run', '--project', path.resolve('/src/gg-evals/engine'), 'gg-eval']);
    expect(cmd.viaUv).toBe(true);
    expect(cmd.env.UV_PROJECT_ENVIRONMENT).toBeUndefined();
  });

  it('runs the bundled engine source when packaged, keeping its environment out of the app', () => {
    const cmd = resolveEngine(
      setup({ packaged: true, isExecutable: (f) => f === '/Users/me/.local/bin/uv' }),
    );
    expect(cmd.file).toBe('/Users/me/.local/bin/uv');
    expect(cmd.args).toEqual([
      'run',
      '--frozen',
      '--no-dev',
      '--no-editable',
      '--project',
      '/Applications/gg-eval.app/Contents/Resources/engine',
      'gg-eval',
    ]);
    expect(cmd.env.UV_PROJECT_ENVIRONMENT).toBe(
      path.join('/Users/me/Library/Application Support/gg-eval', 'engine-env'),
    );
  });

  it('reports a missing uv instead of running a bare name', () => {
    expect(() => resolveEngine(setup())).toThrow(UvMissing);
    expect(() => resolveEngine(setup({ packaged: true }))).toThrow(UvMissing);
  });

  it('only looks for uv in full PATH entries', () => {
    const s = setup({ isExecutable: (f) => f.endsWith('/uv') || f === 'uv' });
    expect(findUv(s, { PATH: '.:bin::relative/dir' })).toBeNull();
    expect(findUv(s, { PATH: '.:/usr/bin' })).toBe('/usr/bin/uv');
  });

  it('prefers uv on the PATH it was given', () => {
    const cmd = resolveEngine(
      setup({
        env: { PATH: '/custom/bin' },
        isExecutable: (f) => f === '/custom/bin/uv' || f.endsWith('.local/bin/uv'),
      }),
    );
    expect(cmd.file).toBe('/custom/bin/uv');
  });
});

describe('widenPath', () => {
  it('adds the usual folders after the given PATH, once', () => {
    const env = widenPath({ PATH: '/usr/bin:/opt/homebrew/bin' }, 'darwin', '/Users/me');
    expect(env.PATH).toBe(
      '/usr/bin:/opt/homebrew/bin:/Users/me/.local/bin:/Users/me/.cargo/bin:/usr/local/bin',
    );
  });

  it('keeps the Windows Path key and separator', () => {
    const env = widenPath({ Path: 'C:\\Windows' }, 'win32', 'C:\\Users\\me');
    expect(env.Path?.split(';')[0]).toBe('C:\\Windows');
    expect(env.PATH).toBeUndefined();
  });
});
