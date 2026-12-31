import { describe, expect, it } from 'vitest';
import {
  canRun,
  changeText,
  compareFrom,
  compareTasks,
  comparisonText,
  movement,
  noScoreShort,
  noScoreText,
  overlaps,
  pairsOf,
  partnerOf,
  sharedText,
  stillThere,
} from '../src/renderer/history';
import type { CatalogEntry, FoundAgent, RunResult, TaskOutcome } from '../src/shared/api';

// The engine's Wilson interval at 95%.
function wilson(k: number, n: number): [number, number] {
  const z = 1.96;
  const s = k / n;
  const middle = s + (z * z) / (2 * n);
  const spread = z * Math.sqrt((s * (1 - s)) / n + (z * z) / (4 * n * n));
  return [
    k === 0 ? 0 : (middle - spread) / (1 + (z * z) / n),
    k === n ? 1 : (middle + spread) / (1 + (z * z) / n),
  ];
}

function run(correct: number, graded: number, over: Partial<RunResult> = {}): RunResult {
  return {
    evalId: 'simpleqa_verified',
    agent: 'research',
    when: '2026-12-16T09:00:00+00:00',
    scores: [
      { name: 'correct', count: correct },
      { name: 'incorrect', count: graded - correct },
    ],
    graded,
    likely: graded ? wilson(correct, graded) : null,
    errors: [],
    grader: 'g',
    publishedGrader: null,
    userModel: null,
    publishedUserModel: null,
    note: null,
    agentTokens: null,
    graderTokens: null,
    userTokens: null,
    fullRunTokens: null,
    tasks: null,
    evalTasks: 1000,
    agentType: null,
    agentModel: null,
    evalVersion: null,
    ggEvalVersion: null,
    agentOn: null,
    runOn: null,
    paidBy: { agent: null, grader: null, customer: null },
    log: `/${String(correct)}-${String(graded)}-${over.when ?? ''}-${over.agent ?? ''}`,
    ...over,
  };
}

describe('pairsOf', () => {
  it('groups runs by agent and eval, newest first, with the pair run last at the top', () => {
    const pairs = pairsOf([
      run(1, 5, { when: '2026-12-10T00:00:00Z' }),
      run(2, 5, { when: '2026-12-12T00:00:00Z', agent: 'support' }),
      run(3, 5, { when: '2026-12-14T00:00:00Z' }),
      run(4, 5, { when: '2026-12-11T00:00:00Z', evalId: 'browse_comp' }),
    ]);
    expect(pairs.map((p) => [p.agent, p.evalId, p.runs.map((r) => r.when.slice(8, 10))])).toEqual([
      ['research', 'simpleqa_verified', ['14', '10']],
      ['support', 'simpleqa_verified', ['12']],
      ['research', 'browse_comp', ['11']],
    ]);
  });
});

describe('a change since the run before', () => {
  const older = run(40, 100, { when: '2026-12-16T09:00:00Z' });

  it('is up or down only when the ranges are apart', () => {
    expect(movement(run(65, 100), older)).toBe('up');
    expect(changeText(run(65, 100), older)).toMatch(/^up 25 points from 40% on Dec 16/);
    expect(movement(run(15, 100), older)).toBe('down');
    expect(changeText(run(15, 100), older)).toMatch(/^down 25 points from 40% on /);
  });

  it('is within the noise when they overlap, however far apart the scores', () => {
    // 3 of 5 and 2 of 5: twenty points, and the same as far as five tasks can tell.
    expect(movement(run(3, 5), run(2, 5))).toBe('noise');
    expect(changeText(run(3, 5), run(2, 5))).toMatch(/^within the noise of 40% on /);
  });

  it('is nothing when either run has no score', () => {
    expect(changeText(run(3, 5), run(0, 0))).toBeNull();
    expect(movement(run(0, 0), run(3, 5))).toBeNull();
  });

  it('counts the points from the percents shown', () => {
    expect(changeText(run(200, 300), run(100, 300))).toMatch(/^up 34 points from 33%/);
  });
});

describe('overlaps', () => {
  it('counts touching ends as overlapping', () => {
    expect(overlaps([0.2, 0.4], [0.4, 0.6])).toBe(true);
    expect(overlaps([0.2, 0.39], [0.4, 0.6])).toBe(false);
  });
});

describe('a run with no score', () => {
  it('says that every task failed, and the first failure', () => {
    const r = run(0, 0, { errors: ['AgentError(no answer)\nTraceback …', 'second'] });
    expect(noScoreText(r)).toBe(
      'All 2 tasks failed, so there is no score. The first failure said: AgentError(no answer)',
    );
    expect(noScoreShort(r)).toBe('all 2 tasks failed');
    const failure = { reason: 'Your agent stopped.', help: null, tasks: 1, error: 'x' };
    expect(noScoreText({ ...r, failures: [{ ...failure, tasks: 2 }] })).toBe(
      'All 2 tasks failed, so there is no score. Your agent stopped.',
    );
    expect(noScoreText({ ...r, failures: [failure, failure] })).toBe(
      'All 2 tasks failed, so there is no score. The first failure: Your agent stopped.',
    );
    expect(noScoreText(run(0, 0, { errors: ['x'] }))).toMatch(/^The one task failed/);
    expect(noScoreText(run(0, 0))).toBe('No task was graded, so there is no score.');
  });
});

describe('comparisonText', () => {
  it('says two agents can’t be told apart when their ranges overlap', () => {
    expect(comparisonText(run(3, 5), run(2, 5, { agent: 'support' }))).toBe(
      "The ranges overlap, so these runs can't tell research and support apart. More tasks would narrow both.",
    );
  });

  it('names the better agent when they are apart', () => {
    expect(comparisonText(run(20, 100), run(70, 100, { agent: 'support' }))).toBe(
      "The ranges don't overlap, so support likely does better than research on the whole eval.",
    );
  });

  it('names one agent’s runs by their dates', () => {
    expect(
      comparisonText(
        run(70, 100, { when: '2026-12-18T09:00:00Z' }),
        run(20, 100, { when: '2026-12-16T09:00:00Z' }),
      ),
    ).toBe(
      "The ranges don't overlap, so the difference is likely real: the Dec 18 run did better than the Dec 16 run.",
    );
  });

  it('says when one has no score', () => {
    expect(comparisonText(run(3, 5), run(0, 0, { agent: 'support' }))).toBe(
      'There is no score for support, so there is nothing to compare yet.',
    );
    expect(comparisonText(run(0, 0), run(0, 0, { agent: 'support' }))).toMatch(/^Neither run/);
  });
});

describe('canRun', () => {
  const entry = (id: string, kind: string, cantRun: string | null = null) =>
    ({ id, kind, cantRun }) as CatalogEntry;
  const catalog = [
    entry('simpleqa_verified', 'question'),
    entry('tau2_retail', 'tools'),
    entry('terminal_bench', 'container', 'not yet'),
  ];
  const agent = (type: string): FoundAgent => ({
    name: 'research',
    type,
    about: null,
    model: null,
  });
  const abilities = (a: FoundAgent, runs: RunResult[] = []) =>
    canRun(a, runs, catalog).map((c) => `${c.kind} ${c.ability}`);

  it('takes questions from any agent, and containers from none yet', () => {
    expect(abilities(agent('langgraph'))).toEqual(['question yes', 'tools maybe', 'container no']);
  });

  it("knows Claude Code can't take an eval's tools", () => {
    expect(abilities(agent('claude-code'))).toEqual(['question yes', 'tools no', 'container no']);
  });

  it("knows a command and a web address can't be given an eval's tools, whatever ran before", () => {
    for (const type of ['command', 'http'])
      expect(abilities(agent(type), [run(3, 5, { evalId: 'tau2_retail' })])).toEqual([
        'question yes',
        'tools no',
        'container no',
      ]);
  });

  it('knows a Python agent takes tools once it has run a tools eval with a grade', () => {
    expect(abilities(agent('python'), [run(3, 5, { evalId: 'tau2_retail' })])[1]).toBe('tools yes');
    expect(abilities(agent('python'), [run(0, 0, { evalId: 'tau2_retail' })])[1]).toBe(
      'tools maybe',
    );
  });
});

describe('partnerOf', () => {
  const newest = run(12, 20, { when: '2026-12-18T09:00:00+00:00' });
  const older = run(2, 5, { when: '2026-12-16T09:00:00+00:00' });
  const other = run(3, 5, { when: '2026-12-17T09:00:00+00:00', agent: 'support' });
  const elsewhere = run(1, 4, { evalId: 'browse_comp', when: '2026-12-15T09:00:00+00:00' });

  it("picks the same agent's run before", () => {
    expect(partnerOf([newest, older, other, elsewhere], newest.log)).toBe(older.log);
  });

  it("picks another agent's run when there is no run before", () => {
    expect(partnerOf([newest, older, other], older.log)).toBe(other.log);
  });

  it('has nothing for a run alone on its eval', () => {
    expect(partnerOf([newest, elsewhere], elsewhere.log)).toBeNull();
    expect(partnerOf([newest], '/missing')).toBeNull();
  });
});

describe('findings from the review of the screens for results', () => {
  it("keeps the engine's order for runs in the same second", () => {
    const when = '2026-12-18T09:00:00+00:00';
    const latest = run(5, 5, { when, log: '/latest' });
    const previous = run(0, 5, { when, log: '/previous' });
    const old = run(3, 5, { when: '2026-12-10T09:00:00+00:00', log: '/old' });
    const all = [latest, previous, old];
    expect(pairsOf(all)[0]?.runs.map((r) => r.log)).toEqual(['/latest', '/previous', '/old']);
    expect(partnerOf(all, '/latest')).toBe('/previous');
    expect(comparisonText(previous, latest, all)).toBe(
      "The ranges don't overlap, so the difference is likely real: the newer run did better than the older run.",
    );
  });

  it('counts failed tasks and tasks not graded apart', () => {
    const r = run(0, 0, { errors: ['AgentError(timeout)'] });
    expect(noScoreShort(r, 3)).toBe('1 failed, 2 not graded');
    expect(noScoreText(r, 3)).toBe(
      "1 task failed and 2 weren't graded, so there is no score. The first failure said: AgentError(timeout)",
    );
    expect(noScoreText(run(0, 0), 2)).toBe('None of the 2 tasks was graded, so there is no score.');
  });

  it('finds the first failure past a blank first line', () => {
    expect(noScoreText(run(0, 0, { errors: ['\nAgent timed out', 'second'] }))).toBe(
      'All 2 tasks failed, so there is no score. The first failure said: Agent timed out',
    );
  });

  it("writes an agent's name as it is", () => {
    expect(comparisonText(run(0, 0, { agent: 'support' }), run(3, 5, { agent: 'Support' }))).toBe(
      'There is no score for support, so there is nothing to compare yet.',
    );
  });

  it("says Claude Code can't take tools whatever ran under its name before", () => {
    const retail = { id: 'retail', kind: 'tools', cantRun: null } as CatalogEntry;
    const before = run(3, 5, { evalId: 'retail', agent: 'helper' });
    const agent: FoundAgent = { name: 'helper', type: 'claude-code', about: null, model: null };
    expect(canRun(agent, [before], [retail]).find((c) => c.kind === 'tools')?.ability).toBe('no');
  });

  it('sets the run checked against another agent, else the newest', () => {
    expect(compareFrom(['/old'], '/new')).toBe('/old');
    expect(compareFrom([], '/new')).toBe('/new');
  });

  it('forgets a checked run the list no longer has', () => {
    expect(stillThere(['/a', '/gone'], [run(1, 5, { log: '/a' })])).toEqual(['/a']);
  });
});

describe('two runs task by task', () => {
  const t = (
    id: string,
    outcome: TaskOutcome['outcome'],
    epoch: number | null = null,
  ): TaskOutcome => ({
    id,
    outcome,
    epoch,
  });
  const names: [string, string] = ['the Dec 18 run', 'the Dec 10 run'];

  it('counts the tasks both ran by who got them right, and lists those that ended differently', () => {
    const a = run(3, 5, {
      tasks: [
        t('7', 'correct'),
        t('2', 'correct'),
        t('9', 'incorrect'),
        t('4', 'correct'),
        t('1', 'error'),
      ],
    });
    const b = run(2, 5, {
      tasks: [
        t('7', 'correct'),
        t('2', 'incorrect'),
        t('9', 'correct'),
        t('4', 'correct'),
        t('1', 'not_graded'),
      ],
    });
    expect(compareTasks(a, b)).toMatchObject({
      shared: 5,
      bothRight: 2,
      onlyA: 1,
      onlyB: 1,
      neither: 1,
      differ: [
        { id: '2', epoch: null, a: { outcome: 'correct' }, b: { outcome: 'incorrect' } },
        { id: '9', epoch: null, a: { outcome: 'incorrect' }, b: { outcome: 'correct' } },
        { id: '1', epoch: null, a: { outcome: 'error' }, b: { outcome: 'not_graded' } },
      ],
    });
    expect(sharedText(a, b, names)).toBe('Both ran the same 5 tasks.');
  });

  it('matches tasks by id and epoch', () => {
    const a = run(1, 2, { tasks: [t('7', 'correct', 1), t('7', 'incorrect', 2)] });
    const b = run(1, 1, { tasks: [t('7', 'correct', 2)] });
    expect(compareTasks(a, b)).toMatchObject({ shared: 1, onlyB: 1 });
  });

  it('takes a task without an epoch as epoch 1', () => {
    const a = run(1, 1, { tasks: [t('7', 'correct')] });
    const b = run(1, 1, { tasks: [t('7', 'incorrect', 1)] });
    expect(compareTasks(a, b)).toMatchObject({ shared: 1, onlyA: 1 });
  });

  it('says "is" of a single shared task', () => {
    const one = run(1, 1, { tasks: [t('3', 'correct')] });
    const five = run(1, 5, { tasks: ['3', '8', '1', '6', '2'].map((id) => t(id, 'correct')) });
    expect(sharedText(one, five, names)).toMatch(/1 task of .+ is the first of the 5/);
  });

  it("sets a smaller run's tasks against the first of a larger one's", () => {
    const five = ['3', '8', '1', '6', '2'].map((id) => t(id, 'correct'));
    const twenty = [
      ...five,
      ...Array.from({ length: 15 }, (_, i) => t(`x${String(i)}`, 'incorrect')),
    ];
    const [small, large] = [run(5, 5, { tasks: five }), run(5, 20, { tasks: twenty })];
    expect(compareTasks(large, small)?.shared).toBe(5);
    expect(sharedText(large, small, names)).toBe(
      'A run of fewer tasks takes the first of the same order, so the 5 tasks of the Dec 10 run are the first of the 20 of the Dec 18 run, and those are set side by side.',
    );
  });

  it('says how many tasks they share, or that they share none', () => {
    const a = run(1, 2, { tasks: [t('1', 'correct'), t('2', 'incorrect')] });
    const b = run(1, 2, { tasks: [t('2', 'correct'), t('3', 'correct')] });
    expect(sharedText(a, b, names)).toBe('They have 1 task in common, of 2 and 2.');
    const c = run(1, 1, { tasks: [t('9', 'correct')] });
    expect(compareTasks(a, c)?.shared).toBe(0);
    expect(sharedText(a, c, names)).toBe(
      'They have no task in common, so there is nothing to set side by side.',
    );
  });

  it("says which run doesn't record its tasks", () => {
    const known = run(1, 1, { tasks: [t('1', 'correct')] });
    const old = run(1, 1, { tasks: null });
    expect(compareTasks(known, old)).toBeNull();
    expect(sharedText(known, old, names)).toBe(
      "There are no tasks recorded for the Dec 10 run: gg-eval didn't keep them for runs that old, so the two can't be set side by side task by task.",
    );
    expect(sharedText(old, old, names)).toMatch(/^Neither run records its tasks/);
  });
});
