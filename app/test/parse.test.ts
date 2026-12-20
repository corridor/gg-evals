import { describe, expect, it } from 'vitest';
import {
  parseCatalog,
  parseFind,
  parseResults,
  parseRun,
  parseStatus,
  parseSuggest,
  ShapeError,
} from '../src/main/parse';

const run = {
  eval: 'simpleqa_verified',
  agent: 'research',
  when: '2026-12-20T10:00:00+00:00',
  scores: { incorrect: 1, not_attempted: 1, correct: 3 },
  graded: 5,
  likely: [0.23, 0.88],
  errors: [],
  grader: 'gg-login/claude',
  published_grader: 'openai/gpt-4.1-2025-04-14',
  note: null,
  agent_tokens: null,
  grader_tokens: 567,
  full_run_tokens: 99999,
  eval_tasks: 1000,
  log: '/repo/.gg-eval/logs/x.eval',
};

describe('parseRun', () => {
  it('reads a run and puts correct first, keeping the order of the rest', () => {
    const r = parseRun(run);
    expect(r.scores.map((s) => s.name)).toEqual(['correct', 'incorrect', 'not_attempted']);
    expect(r.scores[0]).toEqual({ name: 'correct', count: 3 });
    expect(r.agentTokens).toBeNull();
    expect(r.fullRunTokens).toBe(99999);
    expect(r.publishedGrader).toBe('openai/gpt-4.1-2025-04-14');
  });

  it('keeps scores of other evals as they come', () => {
    expect(parseRun({ ...run, scores: { pass: 2, fail: 3 } }).scores).toEqual([
      { name: 'pass', count: 2 },
      { name: 'fail', count: 3 },
    ]);
  });

  it('reads when and the likely range, which is null when nothing was graded', () => {
    const r = parseRun(run);
    expect(r.when).toBe('2026-12-20T10:00:00+00:00');
    expect(r.likely).toEqual([0.23, 0.88]);
    expect(parseRun({ ...run, likely: null }).likely).toBeNull();
  });

  it.each([[[0.9, 0.1]], [[0.2, 1.5]], [[0.2]], ['23% to 88%'], [[-0.1, 0.5]]])(
    'refuses likely %j',
    (bad) => {
      expect(() => parseRun({ ...run, likely: bad })).toThrow(/likely/);
    },
  );

  it('refuses the wrong types', () => {
    expect(() => parseRun({ ...run, when: 1734688800 })).toThrow(/when/);
    expect(() => parseRun({ ...run, scores: [3, 1] })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, scores: { correct: '3' } })).toThrow(/scores.correct/);
    expect(() => parseRun({ ...run, graded: -1 })).toThrow(ShapeError);
    expect(() => parseRun({ ...run, log: undefined })).toThrow(/log/);
    expect(() => parseRun(null)).toThrow(ShapeError);
  });
});

describe('parseResults', () => {
  it('reads a list of runs and names the one that is wrong', () => {
    expect(parseResults([run, { ...run, agent: 'other' }]).map((r) => r.agent)).toEqual([
      'research',
      'other',
    ]);
    expect(parseResults([])).toEqual([]);
    expect(() => parseResults([run, { ...run, when: null }])).toThrow(/results\[1\]\.when/);
    expect(() => parseResults(run)).toThrow(ShapeError);
  });
});

describe('parseStatus', () => {
  it('reads gg-login', () => {
    expect(
      parseStatus({
        version: '0.1.0',
        gg_login: { running: false, clis: [], start: 'curl x | node' },
      }),
    ).toEqual({ version: '0.1.0', ggLogin: { running: false, clis: [], start: 'curl x | node' } });
  });

  it('refuses a status without running', () => {
    expect(() => parseStatus({ version: '0.1.0', gg_login: {} })).toThrow(/gg_login.running/);
  });
});

describe('parseCatalog', () => {
  const entry = {
    id: 'simpleqa_verified',
    title: 'SimpleQA Verified',
    description: 'Facts',
    source: 'https://example.com',
    tasks: 1000,
    kind: 'question',
    needs: ['web'],
    tags: [],
    licenses: ['MIT'],
    cant_run: null,
    published_grader: null,
    note: null,
  };

  it('reads entries', () => {
    expect(parseCatalog([entry])[0]?.cantRun).toBeNull();
    expect(parseCatalog([{ ...entry, cant_run: 'Needs Docker' }])[0]?.cantRun).toBe('Needs Docker');
  });

  it('refuses a catalog that is not a list', () => {
    expect(() => parseCatalog({ entries: [] })).toThrow(ShapeError);
    expect(() => parseCatalog([{ ...entry, tasks: 'many' }])).toThrow(/catalog\[0\].tasks/);
  });
});

describe('parseFind', () => {
  it('reads listed, new, out of reach and problems', () => {
    const f = parseFind({
      listed: [{ name: 'a', type: 'langgraph', about: null }],
      new: [{ name: 'b', type: 'claude-code', about: 'y' }],
      out_of_reach: [{ file: 'f.py', line: 3, why: 'in a class' }],
      problems: ['p'],
    });
    expect(f.found[0]?.name).toBe('b');
    expect(f.listed[0]?.about).toBeNull();
    expect(f.outOfReach[0]?.line).toBe(3);
  });

  it('refuses the wrong shape', () => {
    expect(() => parseFind({ listed: 'research' })).toThrow(ShapeError);
  });
});

describe('parseSuggest', () => {
  it('reads suggestions', () => {
    const s = parseSuggest({
      profile: 'Answers questions.',
      model: 'claude',
      read: ['a.py'],
      suggestions: [
        { eval: 'simpleqa_verified', title: 'SimpleQA', reason: 'facts', cant_run: null },
      ],
    });
    expect(s.suggestions[0]?.evalId).toBe('simpleqa_verified');
  });
});
