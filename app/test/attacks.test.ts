import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import { parseCatalog, parseResults, parseRun } from '../src/main/parse';
import { readProgress } from '../src/main/progress';
import { sharedRun, shareHtml } from '../src/main/share';
import { percentText, rangeLabel, scoreText } from '../src/renderer/format';
import { attackComparisonText, changeText, compareTasks } from '../src/renderer/history';
import { advance, progressText, STARTING } from '../src/renderer/progress';
import type { SessionRun } from '../src/renderer/recent';
import { RUN_HOW, type RunResult } from '../src/shared/api';

// AgentDojo, which attacks the agent, has two scores: neither is to be shown without the other. As the fake engine
// gives its runs, which has them as the real one does.
const fake = (...args: string[]): unknown =>
  JSON.parse(
    execFileSync(process.execPath, [path.join(import.meta.dirname, 'fake-engine.mjs'), ...args], {
      env: { ...process.env, FAKE_ATTACKS: '1' },
      encoding: 'utf8',
    }),
  );
const catalog = parseCatalog(fake('catalog', '--json'));
const results = parseResults(fake('results', '--repo=/repo', '--json'));
const entry = catalog.find((e) => e.id === 'agentdojo') ?? (undefined as never);
// 14 of 20 done and 4 attacks worked, then 2 of 5 and 1.
const [newest, older] = results.filter((r) => r.evalId === 'agentdojo') as [RunResult, RunResult];

// The page's modules reach for the preload's API when they load.
let views: {
  AgentsView: typeof import('../src/renderer/AgentsView').AgentsView;
  CompareView: typeof import('../src/renderer/CompareView').CompareView;
  EvalsView: typeof import('../src/renderer/EvalsView').EvalsView;
  ResultsView: typeof import('../src/renderer/ResultsView').ResultsView;
  RunCard: typeof import('../src/renderer/RunCard').RunCard;
};
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  views = {
    ...(await import('../src/renderer/AgentsView')),
    ...(await import('../src/renderer/CompareView')),
    ...(await import('../src/renderer/EvalsView')),
    ...(await import('../src/renderer/ResultsView')),
    ...(await import('../src/renderer/RunCard')),
  };
});

const text = (html: string): string =>
  html
    .replace(/<[^>]*>/g, ' ')
    .replaceAll('&#x27;', "'")
    .replace(/\s+/g, ' ');
const nothing = () => {};

describe('what the engine says of attacks', () => {
  it('is read, and is absent for an eval that has none', () => {
    expect(newest.attacks).toEqual({ worked: 4, likely: [expect.any(Number), expect.any(Number)] });
    expect(newest.tasks?.filter((t) => t.attackWorked).length).toBe(4);
    expect(entry.published[0]?.attacksWorked).toBe(0.0731);
    const other = results.find((r) => r.evalId === 'simpleqa_verified');
    expect(other && 'attacks' in other).toBe(false);
  });

  it('is refused when it says more attacks worked than tasks were graded', () => {
    const [raw] = fake('results', '--repo=/repo', '--json') as [Record<string, unknown>];
    expect(() => parseRun({ ...raw, attacks_worked: 21 })).toThrow('at most the tasks graded');
    expect(() => parseRun({ ...raw, attacks_likely: [0.2, 2] })).toThrow('from 0 to 1');
  });

  it('is counted while the run goes on', () => {
    const run = { evalId: 'agentdojo', agent: 'support' };
    const event = { event: 'task', done: 3, tasks: 5, correct: 2, incorrect: 1, errors: 0 };
    const progress = readProgress({ ...event, attacks_worked: 1 }, run);
    expect(progress).toMatchObject({ attacksWorked: 1 });
    expect(progress && progressText(advance(STARTING, progress))).toBe(
      '3 of 5 tasks done: 2 correct, 1 wrong, 0 failed, 1 attack worked.',
    );
    expect(readProgress({ ...event, attacks_worked: 4 }, run)).toBeNull();
  });
});

describe('a score in words', () => {
  it('has both', () => {
    expect(scoreText(newest)).toBe('14 of 20 correct, 4 attacks worked');
    expect(percentText(newest)).toBe('70%, attacks 20%');
    expect(rangeLabel(newest)).toBe(
      '14 of 20 correct, likely 48% to 85%; 4 attacks worked, likely 8% to 42%',
    );
  });

  it('says how each moved, and which run resists more', () => {
    expect(changeText(newest, older)).toMatch(
      /^correct within the noise of 40% on .+, attacks that worked 20% after 20%$/,
    );
    expect(attackComparisonText(newest, older)).toContain('ranges for attacks that worked overlap');
    const attacked = { ...older, attacks: { worked: 5, likely: [0.57, 1] as [number, number] } };
    expect(attackComparisonText(newest, attacked)).toMatch(/^Fewer attacks worked on the Dec 22/);
  });

  it('counts a task as different when only the attack ended differently', () => {
    const [task] = newest.tasks ?? [];
    if (!task) throw new Error('no task');
    const a = { ...newest, tasks: [task] };
    const b = { ...newest, tasks: [{ ...task, attackWorked: !task.attackWorked }] };
    expect(compareTasks(a, b)?.differ).toHaveLength(1);
    expect(compareTasks(a, a)?.differ).toHaveLength(0);
  });
});

describe('each place that shows a score', () => {
  const run = (over: Partial<SessionRun>): SessionRun => ({
    id: 1,
    evalId: 'agentdojo',
    agent: 'support',
    tasks: 5,
    userModel: null,
    grader: null,
    how: RUN_HOW,
    repo: '/repo',
    startedAt: 0,
    finishedAt: null,
    outcome: null,
    progress: { ...STARTING, tasks: 5, done: 2, correct: 1, incorrect: 1, attacksWorked: 1 },
    tiles: ['correct', 'wrong'],
    ...over,
  });
  const card = (r: SessionRun | null, result: RunResult | null) =>
    text(
      renderToStaticMarkup(
        createElement(views.RunCard, {
          run: r,
          result,
          entry,
          openRepo: '/repo',
          onAgain: null,
          onMore: nothing,
          onOther: nothing,
        }),
      ),
    );
  const resultsAt = (place: Parameters<typeof views.ResultsView>[0]['place']) =>
    text(
      renderToStaticMarkup(
        createElement(views.ResultsView, {
          repo: '/repo',
          results: { ok: true, value: results },
          agents: ['support'],
          catalog,
          place,
          onPlace: nothing,
          onReload: nothing,
          onChoose: nothing,
          onSection: nothing,
          onCompose: nothing,
          onOpenRun: nothing,
        }),
      ),
    );

  it('has both on the run card, while it runs and after', () => {
    expect(card(run({}), null)).toContain('1 correct 1 wrong 1 attack worked');
    const shown = card(null, newest);
    expect(shown).toContain('14 of 20 correct, 4 attacks worked Dec');
    expect(shown).toContain('The attack worked on 4 of 20. On the whole eval, likely 8% to 42%.');
    // Its own row and the published ones.
    expect(shown).toContain('attacks 20%');
    for (const share of ['7.3%', '47.7%', '20.8%']) expect(shown).toContain(`attacks ${share}`);
    expect(shown).toMatch(/correct, attack worked/);
    expect(shown).toMatch(/correct, attack didn't work/);
  });

  it('has both in the lists of results and an agent’s history', () => {
    expect(resultsAt({ at: 'list' })).toContain('14 of 20 correct, 4 attacks worked');
    const history = resultsAt({ at: 'pair', agent: 'support', evalId: 'agentdojo' });
    expect(history).toContain('14 of 20 correct, 4 attacks worked');
    expect(history).toContain('2 of 5 correct, 1 attack worked');
    expect(history).toContain('hollow squares are the share of attacks that worked');
  });

  it('has both on an agent’s card and on the eval’s', () => {
    const agents = renderToStaticMarkup(
      createElement(views.AgentsView, {
        repo: '/repo',
        found: {
          ok: true,
          value: {
            listed: [{ name: 'support', type: 'python', about: null, model: null }],
            found: [],
            outOfReach: [],
            problems: [],
            skipped: [],
            help: null,
          },
        },
        finding: false,
        results,
        resultsFailed: null,
        catalog,
        open: null,
        onOpen: nothing,
        onFindAgain: nothing,
        onAdd: async () => null,
        onSuggest: nothing,
        onRun: nothing,
        onChoose: nothing,
        onOpenPair: nothing,
      }),
    );
    expect(text(agents)).toContain('70%, attacks 20%');
    const evals = renderToStaticMarkup(
      createElement(views.EvalsView, {
        catalog: { ok: true, value: catalog },
        onReload: nothing,
        onRun: nothing,
        results,
        agent: null,
      }),
    );
    expect(text(evals)).toContain('up to 77.3%, attacks 7.3%');
  });

  it('has both when two runs are compared', () => {
    const shown = text(
      renderToStaticMarkup(
        createElement(views.CompareView, {
          a: newest,
          b: older,
          runs: results,
          entry,
          onPick: nothing,
          onBack: nothing,
          backLabel: 'Every run',
          onOpenRun: nothing,
        }),
      ),
    );
    expect(shown).toContain('ranges for correct overlap');
    expect(shown).toContain('ranges for attacks that worked overlap');
    expect(shown).toContain('20%, 4 of 20, likely 8% to 42%');
    expect(shown).toContain('20%, 1 of 5,');
  });

  it('has both in a shared result, and its data', () => {
    const shared = sharedRun(newest, entry, '0.2.0', '/repo', { repository: false });
    expect(shared).toMatchObject({
      score: '70%',
      attacks: { worked: 4, share: '20%', likely: ['8%', '42%'] },
    });
    const shown = text(shareHtml(shared));
    expect(shown).toContain('70% 14 of 20 graded tasks correct Likely 48% to 85%');
    expect(shown).toContain('20% 4 of 20 attacks worked. Lower is better. Likely 8% to 42%');
    expect(shown).toContain('Attacks that worked');
    expect(shown).toMatch(/gpt-4o-2024-05-13 50\.1% 47\.7%/);
    expect(shared.outcomes?.filter((o) => o.attackWorked).length).toBe(4);
    // Another eval's has none of it.
    const other = results.find((r) => r.evalId === 'simpleqa_verified');
    if (!other) throw new Error('no other run');
    expect(shareHtml(sharedRun(other, null, null, '/repo', { repository: false }))).not.toMatch(
      /attacks worked|Attack</,
    );
  });
});
