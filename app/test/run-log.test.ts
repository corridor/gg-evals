import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { isRunLog } from '../src/main/run-log';

let dir: string;
let repo: string;
let logs: string;

beforeEach(() => {
  dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-run-log-')));
  repo = path.join(dir, 'repo');
  logs = path.join(repo, '.gg-eval', 'logs');
  fs.mkdirSync(logs, { recursive: true });
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

describe("a run's log", () => {
  it("is a file in the repository's own folder of logs", () => {
    const log = path.join(logs, 'run.eval');
    fs.writeFileSync(log, '');
    expect(isRunLog(repo, log)).toBe(true);
    fs.writeFileSync(path.join(logs, 'run.json'), '');
    expect(isRunLog(repo, path.join(logs, 'run.json'))).toBe(true);
  });

  it('is not anything else', () => {
    const outside = path.join(dir, 'run.eval');
    fs.writeFileSync(outside, '');
    fs.writeFileSync(path.join(logs, 'notes.txt'), '');
    fs.mkdirSync(path.join(logs, 'deeper'));
    fs.writeFileSync(path.join(logs, 'deeper', 'run.eval'), '');
    fs.symlinkSync(outside, path.join(logs, 'link.eval'));
    fs.symlinkSync(path.join(logs, 'deeper'), path.join(logs, 'sub'));
    fs.writeFileSync(path.join(logs, 'run.eval'), '');
    for (const file of [
      outside,
      path.join(logs, 'notes.txt'),
      path.join(logs, 'deeper', 'run.eval'),
      path.join(logs, 'link.eval'),
      path.join(logs, 'missing.eval'),
      path.join(logs, '..', '..', '..', 'run.eval'),
      `${logs}/sub/../run.eval`,
      'repo/.gg-eval/logs/run.eval',
      7,
    ])
      expect(isRunLog(repo, file)).toBe(false);
  });

  it('is not in a repository whose folder of logs is a link to somewhere else', () => {
    const other = path.join(dir, 'other');
    fs.mkdirSync(other);
    fs.writeFileSync(path.join(other, 'run.eval'), '');
    fs.rmSync(logs, { recursive: true });
    fs.symlinkSync(other, logs);
    expect(isRunLog(repo, path.join(logs, 'run.eval'))).toBe(false);
  });
});
