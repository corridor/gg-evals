import { describe, expect, it } from 'vitest';
import { type Listed, listLooks, listsFrom } from '../src/renderer/list-looks';
import type { ModelLists, Outcome, Status } from '../src/shared/api';

const list = (name: string): Outcome<ModelLists> => ({
  ok: true,
  value: { keys: { openai: [name] }, failed: [], clis: {} },
});

/** Looks whose answers come when `answer` gives them, in any order, and the last that was told. */
function looks() {
  const out: ((said: Outcome<ModelLists>) => void)[] = [];
  const told: Listed[] = [];
  const { look, keysAre } = listLooks(
    () => new Promise((resolve) => out.push(resolve)),
    (now) => told.push(now),
  );
  const answer = async (n: number, name: string) => {
    out[n]?.(list(name));
    await Promise.resolve();
  };
  return { look, keysAre, answer, asked: () => out.length, now: () => told.at(-1) };
}

describe('listLooks', () => {
  it('keeps the last answer up while it asks again', async () => {
    const { look, keysAre, answer, now } = looks();
    keysAre('a');
    look();
    expect(now()).toEqual({ lists: null, asking: true });
    await answer(0, 'openai/one');
    expect(now()).toEqual({ lists: list('openai/one'), asking: false });
    keysAre('a');
    look();
    expect(now()).toEqual({ lists: list('openai/one'), asking: true });
  });

  it('asks again when a key changes before its answer comes, which is then dropped whenever it does', async () => {
    const { look, keysAre, answer, asked, now } = looks();
    keysAre('a');
    look();
    keysAre('b');
    expect(asked()).toBe(2);
    await answer(1, 'openai/new');
    await answer(0, 'openai/old');
    expect(now()).toEqual({ lists: list('openai/new'), asking: false });
  });

  it('drops the lists of a key that was replaced, and asks for no others until a picker opens', async () => {
    const { look, keysAre, answer, asked, now } = looks();
    keysAre('a');
    look();
    await answer(0, 'openai/old');
    keysAre('b');
    expect(now()).toEqual({ lists: null, asking: false });
    expect(asked()).toBe(1);
  });
});

describe('listsFrom', () => {
  it('is another one for another folder, and once a key is added, replaced or removed', () => {
    const status = (...revisions: number[]) =>
      ({
        added: { keys: revisions.map((revision) => ({ provider: 'openai', revision })) },
      }) as unknown as Status;
    const all = [status(), status(1), status(2)].flatMap((s) => [
      listsFrom(null, s),
      listsFrom('/a', s),
    ]);
    expect(new Set(all).size).toBe(6);
    expect(listsFrom('/a', status(1))).toBe(listsFrom('/a', status(1)));
    expect(listsFrom('/a', null)).toBeNull();
  });
});
