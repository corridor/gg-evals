import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { parseRun } from '../src/main/parse';
import { ProgressReader, readLook, readProgress } from '../src/main/progress';
import type { RunProgress } from '../src/shared/api';

const run = { evalId: 'simpleqa_verified', agent: 'research' };
const start = { event: 'start', eval: 'simpleqa_verified', agent: 'research', tasks: 5 };
const task = {
  event: 'task',
  done: 3,
  tasks: 5,
  correct: 1,
  incorrect: 1,
  not_attempted: 0,
  errors: 1,
};

function reader(maxLine?: number) {
  const heard: RunProgress[] = [];
  const r = new ProgressReader(
    (doc) => readProgress(doc, run),
    (p) => heard.push(p),
    maxLine,
  );
  const push = (...pieces: (string | Buffer)[]) => {
    for (const p of pieces) r.push(typeof p === 'string' ? Buffer.from(p) : p);
  };
  return { r, heard, push };
}

const line = (doc: unknown) => `${JSON.stringify(doc)}\n`;

describe('readProgress', () => {
  it('reads start and task events into the shape the window gets', () => {
    expect(readProgress(start, run)).toEqual({ event: 'start', tasks: 5 });
    expect(readProgress(task, run)).toEqual({
      event: 'task',
      done: 3,
      tasks: 5,
      correct: 1,
      incorrect: 1,
      notAttempted: 0,
      errors: 1,
    });
  });

  it('gives null for not attempted when the eval has no such grade', () => {
    const { not_attempted: _, ...rest } = task;
    expect(readProgress(rest, run)).toMatchObject({ notAttempted: null });
  });

  it('reads the models the agent has said it called, and leaves them out before', () => {
    expect(readProgress({ ...task, agent_models: ['gpt-4.1'] }, run)).toMatchObject({
      agentModels: ['gpt-4.1'],
    });
    expect(readProgress(task, run)).not.toHaveProperty('agentModels');
  });

  it("counts a model's name in characters, as the result does", () => {
    const names = (name: string) => ({ ...task, agent_models: [name] });
    expect(readProgress(names('\u{1F600}'.repeat(200)), run)).toMatchObject({ done: 3 });
    expect(readProgress(names('\u{1F600}'.repeat(201)), run)).toBeNull();
  });

  it('counts a task that ended with no grade and no failure as done', () => {
    expect(readProgress({ ...task, correct: 0, errors: 0 }, run)).toMatchObject({ done: 3 });
  });

  it.each([
    ['more done than tasks', { done: 6 }],
    ['counts past the done', { correct: 3 }],
    ['none done', { done: 0, correct: 0, incorrect: 0, errors: 0 }],
    ['a negative count', { incorrect: -1 }],
    ['a fraction', { correct: 0.5 }],
    ['a count as text', { errors: '1' }],
    ['models that are not names', { agent_models: [1] }],
    ['a model on its own', { agent_models: 'gpt-4.1' }],
    ['a huge count', { tasks: 1e12 }],
    ['not attempted as text', { not_attempted: 'none' }],
    ['a missing count', { incorrect: undefined }],
    ['NaN', { done: Number.NaN }],
  ])('drops a task event with %s', (_why, change) => {
    expect(readProgress({ ...task, ...change }, run)).toBeNull();
  });

  it('drops a start for another eval or agent, or with no tasks count', () => {
    expect(readProgress({ ...start, eval: 'browse_comp' }, run)).toBeNull();
    expect(readProgress({ ...start, agent: 'support' }, run)).toBeNull();
    expect(readProgress({ ...start, tasks: -1 }, run)).toBeNull();
  });

  it('drops anything that is not a known event', () => {
    for (const doc of [null, [], 'task', 5, {}, { event: 'hello' }, { event: 'result' }]) {
      expect(readProgress(doc, run)).toBeNull();
    }
  });
});

describe('ProgressReader', () => {
  it('reads lines split anywhere across chunks, even inside a character', () => {
    const { r, heard, push } = reader();
    const text = line(start) + line({ ...task, done: 1, correct: 1, incorrect: 0, errors: 0 });
    const bytes = Buffer.from(text);
    for (let i = 0; i < bytes.length; i += 7) push(bytes.subarray(i, i + 7));
    // A result whose text has a character of more than one byte, split between two chunks.
    const result = Buffer.from(line({ event: 'result', eval: 'τ²' }));
    const cut = result.indexOf(Buffer.from('τ')) + 1;
    push(result.subarray(0, cut), result.subarray(cut));
    r.end();
    expect(heard.map((p) => p.event)).toEqual(['start', 'task']);
    expect(JSON.parse(r.answer())).toEqual({ event: 'result', eval: 'τ²' });
  });

  it('drops junk, unknown events and impossible counts, and passes nothing on raw', () => {
    const { r, heard, push } = reader();
    push(
      'Downloading the dataset\n',
      '[1, 2]\n',
      '{"event": "hello"}\n',
      '{not json}\n',
      line({ ...task, done: 9 }),
      line(start),
      '\n',
      line(task),
    );
    r.end();
    expect(heard).toEqual([
      { event: 'start', tasks: 5 },
      expect.objectContaining({ event: 'task', done: 3 }),
    ]);
    expect(r.answer()).toBe('');
  });

  it('keeps what a run stopped to have agreed to, when all of it can be read', () => {
    const agree = 'ab'.repeat(16);
    const kept = (doc: object) => {
      const { r, push, heard } = reader();
      push(line({ event: 'agree', agree, ...doc }));
      expect(heard).toEqual([]);
      return r.toAgree;
    };
    const address = 'https://a.example.com/v1';
    const variables = ['A_KEY'];
    expect(kept({ address, variables })).toEqual({ agree, address, variables });
    const command = ['node', 'bot.js'];
    expect(kept({ command, folder: '.' })).toEqual({ agree, command, folder: '.' });
    const codeFrom = path.resolve('my-project');
    expect(kept({ code_from: codeFrom })).toEqual({ agree, codeFrom });
    expect(kept({ command, folder: '.', code_from: codeFrom })).toEqual({
      ...{ agree, command, folder: '.', codeFrom },
    });
    const alsoFrom = path.resolve('elsewhere');
    expect(kept({ code_from: codeFrom, also_from: alsoFrom, remembered: false })).toEqual({
      ...{ agree, codeFrom, alsoFrom, remembered: false },
    });
    expect(kept({ command, folder: '.', code_from: codeFrom, remembered: false })).toEqual({
      ...{ agree, command, folder: '.', codeFrom, remembered: false },
    });
    for (const bad of [
      { code_from: codeFrom, also_from: 'elsewhere' },
      { command, folder: '.', also_from: alsoFrom },
      { code_from: codeFrom, remembered: 'no' },
      { code_from: 'my-project' },
      { code_from: null },
      { code_from: 1 },
      { code_from: `${codeFrom}${'a'.repeat(5000)}` },
      { command, folder: '.', code_from: '' },
      { command: [], folder: '.', code_from: codeFrom },
      { address: 'http://a.example.com', variables: [], code_from: codeFrom },
      { address: 'http://a.example.com', variables: [] },
      { address: 'https://me@a.example.com', variables: [] },
      { address: null, variables: [] },
      { address, variables: null },
      { address, variables: ['Trust me.'] },
      { address, variables: [1] },
      { address, variables: [], agree: 'x --full' },
      { command: [], folder: '.' },
      { command: ['node', 1], folder: '.' },
      { command },
    ])
      expect(kept(bad)).toBeNull();
  });

  it('drops a line longer than its limit, and reads the lines after it', () => {
    const { r, heard, push } = reader(100);
    push(`{"event": "task", "pad": "${'x'.repeat(60)}`, `${'y'.repeat(60)}"}\n`, line(start));
    // Over the limit in one chunk, with the next line in the same chunk.
    push(`${'z'.repeat(150)}\n${line(start)}`);
    r.end();
    expect(r.tooLong).toBe(true);
    expect(heard).toEqual([
      { event: 'start', tasks: 5 },
      { event: 'start', tasks: 5 },
    ]);
  });

  it('reads a last line with no newline', () => {
    const { r, push } = reader();
    push(line(start), JSON.stringify({ event: 'result', graded: 1 }));
    r.end();
    expect(JSON.parse(r.answer())).toEqual({ event: 'result', graded: 1 });
  });

  it('keeps the result line for parseRun, which ignores the event', () => {
    const { r, push } = reader();
    const result = {
      event: 'result',
      eval: 'simpleqa_verified',
      agent: 'research',
      when: '2026-12-20T10:00:00+00:00',
      scores: { correct: 1, incorrect: 0 },
      graded: 1,
      likely: [0.2, 1],
      errors: [],
      grader: 'claude-code/sonnet',
      published_grader: null,
      note: null,
      agent_tokens: null,
      grader_tokens: 5,
      full_run_tokens: null,
      eval_tasks: 1000,
      log: '/l',
    };
    push(line(result));
    r.end();
    expect(parseRun(JSON.parse(r.answer())).graded).toBe(1);
  });
});

describe('a long result', () => {
  it('is read up to the size any other answer may have', () => {
    const { r } = reader();
    const text = JSON.stringify({ event: 'result', errors: ['x'.repeat(20 * 1024 * 1024)] });
    r.push(Buffer.from(`${text}\n`));
    r.end();
    expect(r.tooLong).toBe(false);
    expect(r.answer().length).toBe(text.length);
  });
});

describe('readLook', () => {
  it('reads which file Claude Code opens, and drops anything else', () => {
    expect(readLook({ event: 'start', files: 40 })).toEqual({ file: null, opened: 0 });
    expect(readLook({ event: 'look', file: 'a.py', opened: 1 })).toEqual({
      file: 'a.py',
      opened: 1,
    });
    expect(readLook({ event: 'look', file: null, opened: 1 })).toEqual({ file: null, opened: 1 });
    for (const bad of [
      { event: 'task' },
      { event: 'look', file: 7, opened: 1 },
      { event: 'look', file: 'a.py', opened: -1 },
      { event: 'look', file: 'a'.repeat(5000), opened: 1 },
      'look',
    ])
      expect(readLook(bad)).toBeNull();
  });
});
