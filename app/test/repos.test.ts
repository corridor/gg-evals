import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { RepoStore } from '../src/main/repos';

let dir: string;
let settings: string;
const folders: string[] = [];

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-repos-'));
  settings = path.join(dir, 'data', 'settings.json');
  folders.length = 0;
  for (let i = 0; i < 7; i++) {
    const f = path.join(dir, `repo${String(i)}`);
    fs.mkdirSync(f);
    folders.push(f);
  }
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

const at = (i: number): string => folders[i] ?? '';

describe('RepoStore', () => {
  it('remembers the last five, most recent first, and keeps them', () => {
    const store = new RepoStore(settings);
    for (const f of folders) store.remember(f);
    store.remember(at(3));
    expect(store.list()).toEqual([at(3), at(6), at(5), at(4), at(2)]);
    expect(new RepoStore(settings).list()).toEqual([at(3), at(6), at(5), at(4), at(2)]);
  });

  it('only allows folders the person chose', () => {
    const store = new RepoStore(settings);
    store.remember(at(0));
    expect(store.allowed(at(0))).toBe(at(0));
    expect(store.allowed(at(1))).toBeNull();
    expect(store.allowed(`${at(0)}/..`)).toBeNull();
    expect(store.allowed(42)).toBeNull();
  });

  it('forgets folders that are gone', () => {
    const store = new RepoStore(settings);
    store.remember(at(0));
    fs.rmSync(at(0), { recursive: true });
    expect(store.allowed(at(0))).toBeNull();
    expect(store.list()).toEqual([]);
  });

  it('takes one folder off the list, and touches nothing in it', () => {
    const store = new RepoStore(settings);
    for (const f of folders.slice(0, 3)) store.remember(f);
    const result = path.join(at(1), '.gg-eval', 'logs', 'a.eval');
    fs.mkdirSync(path.dirname(result), { recursive: true });
    fs.writeFileSync(result, 'x');
    expect(store.forget(at(1))).toEqual([at(2), at(0)]);
    expect(store.allowed(at(1))).toBeNull();
    expect(new RepoStore(settings).list()).toEqual([at(2), at(0)]);
    expect(fs.readFileSync(result, 'utf8')).toBe('x');
    expect(store.forget('/not/there')).toEqual([at(2), at(0)]);
  });

  it('clears every folder but the open one', () => {
    const store = new RepoStore(settings);
    for (const f of folders.slice(0, 3)) store.remember(f);
    expect(store.clear(at(1))).toEqual([at(1)]);
    expect(store.allowed(at(2))).toBeNull();
    expect(new RepoStore(settings).list()).toEqual([at(1)]);
    expect(store.clear(null)).toEqual([]);
  });

  it('starts empty when the saved file is damaged', () => {
    fs.mkdirSync(path.dirname(settings), { recursive: true });
    fs.writeFileSync(settings, '{not json');
    expect(new RepoStore(settings).list()).toEqual([]);
    fs.writeFileSync(settings, JSON.stringify({ recentRepos: ['relative', 7, at(1)] }));
    expect(new RepoStore(settings).list()).toEqual([at(1)]);
  });
});
