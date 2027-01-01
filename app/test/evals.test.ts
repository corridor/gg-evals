import { describe, expect, it, vi } from 'vitest';
import {
  askedFor,
  type EvalFilter,
  evalRows,
  firstSentence,
  kindCounts,
  listEvals,
  moreTasks,
  openEval,
  pointsEitherWay,
  roughTokens,
  searchEvals,
  taskOptions,
  taskSteps,
  tokenSource,
  tokensPerTask,
} from '../src/renderer/evals';
import type { CatalogEntry, RunResult } from '../src/shared/api';

// A date is shown without its year only in that year.
vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-31T12:00:00Z') });

const entry = (id: string, over: Partial<CatalogEntry> = {}): CatalogEntry => ({
  id,
  title: id,
  description: '',
  source: '',
  tasks: 100,
  kind: 'question',
  needs: [],
  tags: [],
  licenses: ['MIT'],
  cantRun: null,
  publishedGrader: null,
  publishedUserModel: null,
  note: null,
  published: [],
  publishedNote: null,
  couldLookAdversarial: null,
  ...over,
});

const score = { who: 'A', score: 0.5, setup: '', source: '', readOn: '', also: null };
const catalog = [
  entry('terminal', { kind: 'container', needs: ['docker'], cantRun: 'not yet', tasks: 89 }),
  entry('simple', { tasks: 1000, tags: ['knowledge'], published: [score] }),
  entry('retail', { kind: 'tools', tasks: 114, description: 'Customer service for a shop' }),
  entry('browse', { tasks: 1266, needs: ['web'], published: [score, score] }),
];
const none: EvalFilter = { query: '', kind: null, runnable: false, sort: 'catalog' };
const ids = (filter: Partial<EvalFilter>) =>
  listEvals(catalog, { ...none, ...filter }).map((e) => e.id);

describe('listEvals', () => {
  it("keeps the catalog's order, with the ones that can't run last", () => {
    expect(ids({})).toEqual(['simple', 'retail', 'browse', 'terminal']);
  });

  it('filters by words, kind and whether it can run', () => {
    expect(ids({ query: 'shop customer' })).toEqual(['retail']);
    expect(ids({ query: 'docker' })).toEqual(['terminal']);
    expect(ids({ kind: 'question' })).toEqual(['simple', 'browse']);
    expect(ids({ runnable: true })).toEqual(['simple', 'retail', 'browse']);
  });

  it('sorts by name, size and published scores', () => {
    expect(ids({ sort: 'name' })).toEqual(['browse', 'retail', 'simple', 'terminal']);
    expect(ids({ sort: 'short' })).toEqual(['retail', 'simple', 'browse', 'terminal']);
    expect(ids({ sort: 'published' })).toEqual(['browse', 'simple', 'retail', 'terminal']);
  });

  it('counts each kind as the rest of the filter leaves it', () => {
    expect(kindCounts(catalog, { ...none, kind: 'tools', runnable: true })).toEqual([
      { kind: 'container', count: 0 },
      { kind: 'question', count: 2 },
      { kind: 'tools', count: 1 },
    ]);
  });

  it('finds an eval by the name of its kind', () => {
    expect(searchEvals(catalog, 'tool use').map((e) => e.id)).toEqual(['retail']);
  });
});

describe('how many tasks', () => {
  it('offers only the counts an eval has', () => {
    expect(taskSteps(null)).toEqual([5, 20, 100]);
    expect(taskSteps(89)).toEqual([5, 20]);
    expect(taskSteps(5)).toEqual([]);
  });

  it('steps up from a run to all of them, and no further', () => {
    expect(moreTasks(5, 114)).toBe(20);
    expect(moreTasks(8, 114)).toBe(20);
    expect(moreTasks(100, 114)).toBe('all');
    expect(moreTasks(114, 114)).toBeNull();
    // Again after a run that stopped early: as many as it was asked for, and not as it started.
    expect(askedFor({ evalTasks: 114, notRun: 16 }, 4)).toBe(20);
    expect(askedFor({ evalTasks: 114, notRun: 110 }, 4)).toBe('all');
    expect(askedFor({ evalTasks: 114 }, 20)).toBe(20);
    expect(askedFor({ evalTasks: 114 }, 114)).toBe('all');
  });

  it("says how wide the engine's range is at its widest", () => {
    // Half the width of the Wilson range at 95% for a score of one half.
    expect([5, 20, 100].map(pointsEitherWay)).toEqual([33, 20, 10]);
  });
});

describe('tokensPerTask', () => {
  const run = (over: Partial<RunResult>): RunResult =>
    ({
      evalId: 'retail',
      agent: 'support',
      evalTasks: 100,
      when: '2026-12-01T10:00:00Z',
      graded: 100,
      errors: [],
      fullRunTokens: 5000,
      agentTokens: null,
      graderTokens: 5000,
      userTokens: null,
      ...over,
    }) as RunResult;

  it('works from the newest run of the same eval and agent that can say', () => {
    const runs = [
      run({ agent: 'other', graderTokens: 1 }),
      run({ graded: 0, graderTokens: null }),
      run({ graderTokens: 1990, agentTokens: 10 }),
      run({}),
    ];
    expect(tokensPerTask(runs, 'retail', 'support')).toMatchObject({
      perTask: 20,
      withAgent: true,
      latest: false,
    });
    expect(tokensPerTask(runs, 'retail', null)).toBeNull();
    expect(tokensPerTask(runs, 'simple', 'support')).toBeNull();
  });

  it('goes by a full run, which the engine gives no projection for', () => {
    const runs = [
      run({
        graded: 50,
        evalTasks: 50,
        fullRunTokens: null,
        graderTokens: 60_000,
        agentTokens: 40_000,
      }),
      run({ graded: 5, evalTasks: 50, fullRunTokens: 20_000, graderTokens: 2000 }),
    ];
    const estimate = tokensPerTask(runs, 'retail', 'support');
    expect(estimate).toMatchObject({ perTask: 2000, latest: true });
    expect(estimate && tokenSource(estimate)).toBe('from your last run');
  });

  it('names an older run it goes by, when the newest has failed tasks', () => {
    const runs = [
      run({ errors: ['no answer'], when: '2026-12-18T10:00:00Z' }),
      run({ agentTokens: 100, when: '2026-12-10T10:00:00Z' }),
    ];
    const estimate = tokensPerTask(runs, 'retail', 'support');
    expect(estimate && tokenSource(estimate)).toBe('from your run on Dec 10');
  });

  it("says when the customer's tokens are left out", () => {
    const one = [run({ graded: 1, agentTokens: 24, graderTokens: null, userTokens: null })];
    const estimate = tokensPerTask(one, 'retail', 'support', true);
    expect(estimate && tokenSource(estimate)).toBe("from your last run, without the customer's");
    const neither = [run({ graded: 1, agentTokens: null, graderTokens: null, userTokens: null })];
    expect(tokensPerTask(neither, 'retail', 'support', true)).toBeNull();
    const agentless = [run({ graded: 1, agentTokens: null, graderTokens: null, userTokens: 900 })];
    const only = tokensPerTask(agentless, 'retail', 'support', true);
    expect(only && tokenSource(only)).toBe("from your last run, without the agent's own");
  });

  it('is written roughly', () => {
    expect(roughTokens(209_365)).toBe('210K');
    expect(roughTokens(4_773_522)).toBe('4.8M');
  });
});

describe('findings from the review of the redesign', () => {
  const filter: EvalFilter = { query: '', kind: null, runnable: false, sort: 'catalog' };

  it('finds tool-use evals by the word tools as well as by their label', () => {
    expect(searchEvals(catalog, 'tools').map((e) => e.id)).toContain('retail');
    expect(searchEvals(catalog, 'tool use').map((e) => e.id)).toContain('retail');
  });

  it('draws the full run with its own range, not a fixed one', () => {
    const all = taskOptions(50).at(-1);
    expect(all).toEqual({ tasks: 'all', points: pointsEitherWay(50) });
    expect(pointsEitherWay(50)).toBe(13);
  });

  it('closes the details of an eval the filter no longer shows', () => {
    expect(openEval(catalog, filter, 'retail')?.id).toBe('retail');
    expect(openEval(catalog, { ...filter, query: 'not-in-catalog' }, 'retail')).toBeNull();
  });

  it('offers nothing to pick while suggestions are being asked for', () => {
    const loading = evalRows(catalog, '', null, true);
    expect(loading.thinking).toBe(true);
    expect(loading.rows).toEqual([]);
    expect(evalRows(catalog, 'retail', null, true).rows.map((r) => r.id)).toEqual(['retail']);
  });
});

describe('firstSentence', () => {
  it('is all that a suggestion says in its row', () => {
    const reason =
      'It answers questions, e.g. about v2.0 of a product. It has no tools. So this fits.';
    expect(firstSentence(reason)).toBe('It answers questions, e.g. about v2.0 of a product.');
    expect(firstSentence('No full stop')).toBe('No full stop');
    expect(firstSentence('')).toBe('');
    const suggestions = [{ evalId: 'simple', title: 'Simple', reason, cantRun: null }];
    const fits = { profile: '', model: 'm', read: [], suggestions };
    expect(evalRows(catalog, '', fits, false).rows[0]?.text).toBe(firstSentence(reason));
  });
});
