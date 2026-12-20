import { describe, expect, it } from 'vitest';
import {
  type EvalFilter,
  kindCounts,
  listEvals,
  moreTasks,
  pointsEitherWay,
  roughTokens,
  searchEvals,
  taskSteps,
  tokensPerTask,
} from '../src/renderer/evals';
import type { CatalogEntry, RunResult } from '../src/shared/api';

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
      fullRunTokens: 5000,
      agentTokens: null,
      ...over,
    }) as RunResult;

  it('works from the newest run of the same eval and agent that can say', () => {
    const runs = [
      run({ agent: 'other', fullRunTokens: 1 }),
      run({ fullRunTokens: null }),
      run({ fullRunTokens: 2000, agentTokens: 10 }),
      run({}),
    ];
    expect(tokensPerTask(runs, 'retail', 'support')).toEqual({ perTask: 20, withAgent: true });
    expect(tokensPerTask(runs, 'retail', null)).toBeNull();
    expect(tokensPerTask(runs, 'simple', 'support')).toBeNull();
  });

  it('is written roughly', () => {
    expect(roughTokens(209_365)).toBe('210K');
    expect(roughTokens(4_773_522)).toBe('4.8M');
  });
});
