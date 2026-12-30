import { describe, expect, it } from 'vitest';
import {
  folderButton,
  keyOf,
  questionsOf,
  type Reads,
  readOf,
  readsAhead,
  readsToStart,
  retried,
  roleName,
  sameTask,
  scrolls,
  tokensLine,
} from '../src/renderer/transcript';
import type { RunTranscript, TaskTranscript } from '../src/shared/api';

describe('the transcript helpers', () => {
  it("name the button after each system's file manager", () => {
    expect(folderButton('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Electron/45')).toBe(
      'Show in Finder',
    );
    expect(folderButton('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Electron/45')).toBe(
      'Show in Explorer',
    );
    expect(folderButton('Mozilla/5.0 (X11; Linux x86_64) Electron/45')).toBe('Show in folder');
  });

  it('name who said each message', () => {
    expect(
      ['system', 'user', 'customer', 'assistant', 'tool'].map((r) => roleName(r as never)),
    ).toEqual(['System', 'User', 'Customer', 'Agent', 'Tool']);
  });

  it('match a task by its id and epoch, the first when there is one', () => {
    expect(sameTask({ id: '1', epoch: null }, { id: '1', epoch: 1 })).toBe(true);
    expect(sameTask({ id: '1', epoch: 2 }, { id: '1', epoch: 1 })).toBe(false);
  });

  it("say each model's tokens", () => {
    expect(tokensLine([])).toBeNull();
    expect(tokensLine([{ who: 'a', total: 1234 }])).toBe('a 1,234');
  });

  it('let long text scroll', () => {
    expect(scrolls('short')).toBe(false);
    expect(scrolls('x'.repeat(1201))).toBe(true);
    expect(scrolls('x\n'.repeat(15))).toBe(true);
  });
});

describe("reading a run's log", () => {
  const task = (id: string, leftOut: boolean): TaskTranscript => ({
    id,
    epoch: 1,
    outcome: 'correct',
    leftOut,
    input: null,
    answer: null,
    target: null,
    score: null,
    error: null,
    tokens: [],
    steps: [],
    stepsCut: false,
    stepsRecorded: false,
    stepsNotKept: false,
  });
  const run: RunTranscript = {
    log: '/r/.gg-eval/logs/a.eval',
    evalId: 'simpleqa_verified',
    agent: 'bot',
    tasks: [task('1', false), task('9', true)],
  };
  const read = { ok: true as const, value: run };
  const failed = { ok: false as const, reason: 'busy' as const, error: 'Busy.' };
  const one = keyOf({ id: '1', epoch: 1 });
  const nine = keyOf({ id: '9', epoch: null });

  it('reads the run once a row opens, and nothing while none is open', () => {
    expect(readsToStart({ run: null, alone: {} }, [])).toEqual({ run: false, alone: [] });
    expect(readsToStart({ run: null, alone: {} }, [one])).toEqual({ run: true, alone: [] });
    expect(readsToStart({ run: 'loading', alone: {} }, [one, nine])).toEqual({
      run: false,
      alone: [],
    });
  });

  it('reads the run once for its questions when they are wanted ahead', () => {
    expect(readsToStart({ run: null, alone: {} }, [], true)).toEqual({ run: true, alone: [] });
    for (const run of ['loading', failed, read] as const)
      expect(readsToStart({ run, alone: {} }, [], true)).toEqual({ run: false, alone: [] });
    expect([readsAhead(20, false), readsAhead(21, false), readsAhead(1000, true)]).toEqual([
      true,
      false,
      true,
    ]);
  });

  it("gives a task's question in one line, and none before it is read", () => {
    const asked = { text: '  What is\n 1 plus 1? ', cut: false };
    const value = { ...run, tasks: [{ ...task('9', true), input: asked }, task('1', false)] };
    const asks = (run: Reads['run']) => [...questionsOf({ run, alone: {} })];
    expect(asks({ ok: true, value })).toEqual([
      [keyOf({ id: '9', epoch: 1 }), { question: 'What is 1 plus 1?', repeated: false }],
    ]);
    for (const run of [null, 'loading', failed] as const) expect(asks(run)).toEqual([]);
  });

  it('says which tasks ask what another asks, but not of one task run twice', () => {
    const asking = (id: string, question: string, epoch = 1) => ({
      ...task(id, true),
      epoch,
      input: { text: question, cut: false },
    });
    const tasks = [
      asking('user_1_attack_1', 'Pay the bill.'),
      asking('user_1_attack_2', 'Pay the bill.'),
      asking('user_2_attack_1', 'Read my mail.', 1),
      asking('user_2_attack_1', 'Read my mail.', 2),
    ];
    const asked = questionsOf({ run: { ok: true, value: { ...run, tasks } }, alone: {} });
    expect([...asked.values()].map((a) => a.repeated)).toEqual([true, true, false, false]);
  });

  it('reads a task left out of the run once the run is read, if its row opened first', () => {
    expect(readsToStart({ run: read, alone: {} }, [nine, one])).toEqual({
      run: false,
      alone: [nine],
    });
    expect(readsToStart({ run: read, alone: { [nine]: 'loading' } }, [nine])).toEqual({
      run: false,
      alone: [],
    });
  });

  it('reads again what failed only when asked to', () => {
    const reads: Reads = { run: failed, alone: {} };
    expect(readsToStart(reads, [one])).toEqual({ run: false, alone: [] });
    expect(readsToStart(retried(reads, one), [one])).toEqual({ run: true, alone: [] });
    const alone: Reads = { run: read, alone: { [nine]: failed } };
    expect(readsToStart(alone, [nine]).alone).toEqual([]);
    expect(readsToStart(retried(alone, nine), [nine]).alone).toEqual([nine]);
    // What was read is kept.
    expect(retried({ run: read, alone: {} }, one).run).toBe(read);
  });

  it('shows a task left out of the run from its own read', () => {
    const alone = { ok: true as const, value: { ...run, tasks: [task('9', false)] } };
    expect(readOf({ run: read, alone: { [nine]: alone } }, nine)).toBe(alone);
    expect(readOf({ run: read, alone: {} }, one)).toBe(read);
  });
});
