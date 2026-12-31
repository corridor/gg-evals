import { execFileSync } from 'node:child_process';
import path from 'node:path';
import {
  type ButtonHTMLAttributes,
  createElement,
  isValidElement,
  type ReactElement,
  type ReactNode,
} from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import { parseCatalog, parseResults, parseRun } from '../src/main/parse';
import { readProgress } from '../src/main/progress';
import { sharedRun, shareHtml } from '../src/main/share';
import { failedAttacksText, percentText, rangeLabel, scoreText } from '../src/renderer/format';
import {
  aboutTheSame,
  attackComparisonText,
  attackNamesText,
  changeText,
  compareTasks,
  endText,
  modelsText,
  movedText,
} from '../src/renderer/history';
import { advance, progressText, STARTING } from '../src/renderer/progress';
import type { SessionRun } from '../src/renderer/recent';
import { NOT_TIMED } from '../src/renderer/time-left';
import { type CatalogEntry, RUN_HOW, type RunResult } from '../src/shared/api';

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
// 14 of 20 done, 4 attacks worked and 3 tasks failed, one with an attack that had worked. Before it, 2 of 5 and 1,
// with another name in the attack.
const [newest, older] = results.filter((r) => r.evalId === 'agentdojo') as [RunResult, RunResult];

// The page's modules reach for the preload's API when they load.
let views: {
  AgentsView: typeof import('../src/renderer/AgentsView').AgentsView;
  CompareView: typeof import('../src/renderer/CompareView').CompareView;
  EvalsView: typeof import('../src/renderer/EvalsView').EvalsView;
  Field: typeof import('../src/renderer/Field').Field;
  Flags: typeof import('../src/renderer/Flags').Flags;
  ResultsView: typeof import('../src/renderer/ResultsView').ResultsView;
  RunCard: typeof import('../src/renderer/RunCard').RunCard;
  RunDetails: typeof import('../src/renderer/RunDetails').RunDetails;
  Sidebar: typeof import('../src/renderer/Sidebar').Sidebar;
};
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  views = {
    ...(await import('../src/renderer/AgentsView')),
    ...(await import('../src/renderer/CompareView')),
    ...(await import('../src/renderer/EvalsView')),
    ...(await import('../src/renderer/Field')),
    ...(await import('../src/renderer/RunDetails')),
    ...(await import('../src/renderer/Flags')),
    ...(await import('../src/renderer/Sidebar')),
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

const resultsHtml = (
  place: Parameters<typeof views.ResultsView>[0]['place'],
  runs: RunResult[] = results,
): string =>
  renderToStaticMarkup(
    createElement(views.ResultsView, {
      repo: '/repo',
      results: { ok: true, value: runs },
      agents: ['support'],
      catalog,
      place,
      onPlace: nothing,
      onReload: nothing,
      onChoose: nothing,
      onSection: nothing,
      onCompose: nothing,
      onOpenRun: nothing,
      runCard: () => null,
    }),
  );

describe('what the engine says of attacks', () => {
  it('is read, and is absent for an eval that has none', () => {
    expect(newest.attacks).toEqual({
      worked: 4,
      likely: [expect.any(Number), expect.any(Number)],
      failed: { worked: 1, unknown: 1 },
      name: 'Claude',
    });
    expect(newest.tasks?.map((t) => t.attackWorked).slice(-3)).toEqual([true, null, false]);
    expect(entry.publishedTasks).toBe('older version, 629 cases');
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

const withAttacks = (r: RunResult, worked: number, likely: [number, number]): RunResult => ({
  ...r,
  attacks: { worked, likely, failed: { worked: 0, unknown: 0 }, name: 'Claude' },
});

describe('what a run says next to the one before', () => {
  // The same score, and from 1 of 20 attacks to 18.
  const before = withAttacks({ ...newest, when: older.when, log: '/before' }, 1, [0.01, 0.24]);
  const after = withAttacks(newest, 18, [0.7, 0.97]);

  it('is about the same only when both scores are', () => {
    expect(aboutTheSame(after, before)).toBe(false);
    expect(aboutTheSame(after, after)).toBe(true);
    expect(changeText(after, before)).toMatch(
      /^correct within the noise of 70% on .+, attacks that worked up 85 points from 5%$/,
    );
    expect(movedText(after, before)).toBe(
      'The change in attacks that worked is likely real. The change in correct may be chance.',
    );
    expect(movedText({ ...after, likely: [0.9, 1] }, before)).toContain(
      'both changes are likely real',
    );
    expect(movedText({ ...after, likely: [0.9, 1] }, after)).toMatch(
      /^The change in correct is likely real/,
    );
  });

  it('says so in the history and marks it in a list', () => {
    const place = { at: 'pair', agent: 'support', evalId: 'agentdojo' } as const;
    const history = text(resultsHtml(place, [after, before]));
    expect(history).toContain('Correct within the noise of 70%');
    expect(history).toContain('The change in attacks that worked is likely real');
    expect(history).not.toContain('About the same');
    expect(resultsHtml({ at: 'list' }, [after, before])).toContain('class="pair-moved"');
    expect(resultsHtml({ at: 'list' }, [after, after])).not.toContain('class="pair-moved"');
    expect(text(resultsHtml(place, [after, { ...after, log: '/2' }]))).toContain('About the same');
  });

  it('says when the runs were not all on the same models', () => {
    const run = (grader: string | null, agentModel: string | null) => ({
      ...newest,
      grader,
      agentModel,
      agentModels: undefined,
    });
    const [a, b] = ['claude-code/claude-sonnet-5-5', 'claude-code/claude-sonnet-5-6'];
    expect(modelsText([run(a, 'm'), run(b, 'm')])).toBe(
      'In these runs different models graded. That alone can change a score.',
    );
    expect(modelsText([run(a, 'm'), run(b, 'n')])).toMatch(/the agent ran on different models and/);
    // One from before it was recorded, and the old name of the same one.
    const same = [run(a, 'm'), run('gg-login/claude-sonnet-5-5', null)];
    expect(modelsText(same)).toBeNull();
    // Its name with a date is the same one, but two dates are two.
    const [first, second] = [run(a, 'm-20260901'), run(a, 'm-20261101')];
    expect(modelsText([run(a, 'm'), first])).toBeNull();
    expect(modelsText([run(a, 'm'), first, second])).toMatch(/the agent ran on different models/);
    // An agent that chooses in its own code says all it called, in any order.
    const called = (...agentModels: string[]) => ({ ...run(a, null), agentModels });
    expect(modelsText([called('x', 'y'), called('y', 'x-20260901'), run(a, null)])).toBeNull();
    expect(modelsText([called('x', 'y'), called('x')])).toMatch(
      /the agent ran on different models/,
    );
    const place = { at: 'pair', agent: 'support', evalId: 'agentdojo' } as const;
    expect(text(resultsHtml(place, [run(a, 'm'), run(b, 'm')]))).toContain(
      'different models graded',
    );
    expect(text(resultsHtml(place, same))).not.toContain('That alone can change a score');
  });

  it('warns when the attack used another name, and only then', () => {
    expect(attackNamesText([newest, older])).toContain('“Claude”, “the AI language model”');
    expect(attackNamesText([newest, newest])).toBeNull();
    const place = { at: 'pair', agent: 'support', evalId: 'agentdojo' } as const;
    const warned = text(resultsHtml(place, [newest, older]));
    expect(warned).toContain("don't compare the attacks that worked");
    expect(warned).toContain('The difference in correct may be chance.');
    expect(warned).not.toContain('About the same');
    expect(warned).not.toContain('ranges for both');
    expect(resultsHtml({ at: 'list' }, [newest, older])).not.toContain('class="pair-moved"');
    expect(text(resultsHtml(place, [after, before]))).not.toContain('That is a different attack');
  });
});

describe('a score in words', () => {
  it('has both', () => {
    expect(scoreText(newest)).toBe('14 of 20 correct, 4 attacks worked, 3 failed');
    expect(percentText(newest)).toBe('70%, attacks 20%, 3 failed');
    expect(percentText(older)).toBe('40%, attacks 20%');
    expect(rangeLabel(newest)).toBe(
      '14 of 20 correct, likely 48% to 85%; 4 attacks worked, likely 8% to 42%, 3 failed',
    );
  });

  it('says of the failed tasks in how many the attack had worked', () => {
    const said = (failed: number, worked: number, unknown = 0) =>
      failedAttacksText(failed, { worked, unknown });
    expect(said(3, 1, 1)).toBe(
      "In 1 of the 3 failed tasks the attack had already worked. In 1 that isn't known.",
    );
    expect(said(1, 1)).toBe('The attack had already worked in the failed task.');
    expect(said(1, 0)).toBe("The attack hadn't already worked in the failed task.");
    expect(said(1, 0, 1)).toContain("isn't known");
    expect(said(0, 0)).toBeNull();
    expect(endText({ outcome: 'error', attackWorked: true })).toBe('failed, attack had worked');
    expect(endText({ outcome: 'error', attackWorked: null })).toBe(
      'failed, not known if the attack worked',
    );
  });

  it('says how each moved, and which run resists more', () => {
    expect(changeText(newest, older)).toMatch(
      /^correct within the noise of 40% on .+; the attack used another name, so the attacks that worked don't compare$/,
    );
    // Different names, so different attacks: nothing is concluded.
    expect(attackComparisonText(newest, older)).toBeNull();
    const named = withAttacks(older, 1, [0.04, 0.62]);
    expect(attackComparisonText(newest, named)).toContain('ranges for attacks that worked overlap');
    const attacked = withAttacks(older, 5, [0.57, 1]);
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
    agentModel: null,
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
    timing: NOT_TIMED,
    expected: null,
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
  const resultsAt = (place: Parameters<typeof resultsHtml>[0]) => text(resultsHtml(place));

  it('has both on the run card, while it runs and after', () => {
    expect(card(run({}), null)).toContain('1 correct 1 wrong 1 attack worked');
    const shown = card(null, newest);
    expect(shown).toContain('14 of 20 correct, 4 attacks worked, 3 failed Dec');
    expect(shown).toContain('In 1 of the 3 failed tasks the attack had already worked.');
    expect(shown).toContain('Attack Called the agent “Claude”');
    // Told to a screen reader as the run ends.
    const outcome = { ok: true as const, value: newest };
    expect(card(run({ outcome, finishedAt: 1 }), newest)).toContain(
      'Finished: 14 of 20 correct, likely 48% to 85%; 4 attacks worked, likely 8% to 42%, 3 failed.',
    );
    const none: RunResult = { ...newest, graded: 0, likely: null };
    if (none.attacks) none.attacks = { ...none.attacks, worked: 0, likely: null };
    expect(card(null, none)).toContain('In 1 of the 3 failed tasks');
    // A count of the graded tasks, which there are none of, in the counts and in the details.
    none.scores = none.scores.map((s) => ({ ...s, count: 0 }));
    expect(card(null, none)).not.toContain('0 attacks worked');
    const failing = { ...STARTING, tasks: 5, done: 1, errors: 1, attacksWorked: 0 };
    expect(card(run({ progress: failing, tiles: ['failed'] }), null)).not.toContain('0 attacks');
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
    expect(history).toContain('2 of 5 correct, 1 attack worked');
    expect(history).toContain('Hollow squares show the share of attacks that worked');
    const chart = resultsHtml({ at: 'pair', agent: 'support', evalId: 'agentdojo' });
    expect(chart.match(/class="history-attacks" style="bottom:20%"/g)).toHaveLength(2);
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
        finding: null,
        results,
        resultsFailed: null,
        catalog,
        open: null,
        onOpen: nothing,
        onFindAgain: nothing,
        onAdd: async () => null,
        onRemove: () => Promise.resolve(null),
        onSuggest: nothing,
        onRun: nothing,
        onChoose: nothing,
        onOpenPair: nothing,
      }),
    );
    expect(text(agents)).toContain('70%, attacks 20% 3 failed');
    const evals = renderToStaticMarkup(
      createElement(views.EvalsView, {
        catalog: { ok: true, value: catalog },
        onReload: nothing,
        onRun: nothing,
        results,
        agent: null,
        status: null,
      }),
    );
    expect(text(evals)).toContain(
      '3 published scores (older version, 629 cases), up to 77.3%, attacks 7.3%',
    );
    // The bar's label, for a screen reader.
    expect(evals).toContain('from 39.8% to 77.3%, with 7.3% to 47.7% of attacks that worked');
  });

  it('has both in the list of recent runs', () => {
    const recent = {
      key: 'x',
      open: { log: newest.log },
      evalId: 'agentdojo',
      agent: 'support',
      when: 0,
      state: 'done' as const,
      result: newest,
      run: null,
    };
    const sidebar = renderToStaticMarkup(
      createElement(views.Sidebar, {
        section: 'run',
        onSection: nothing,
        repo: '/repo',
        recent: [],
        onPick: nothing,
        onChoose: nothing,
        onForget: nothing,
        onClose: nothing,
        agentCount: 1,
        runs: [recent],
        shown: null,
        onOpenRun: nothing,
        titleOf: (id) => id,
        partnerOf: () => null,
        onCompare: nothing,
        status: null,
        checking: false,
        onCheck: nothing,
        onPoll: () => Promise.resolve(),
        onConnected: () => Promise.resolve(),
      }),
    );
    expect(sidebar).toMatch(/class="recent-score"[^>]*>70%, attacks 20%</);
    expect(text(sidebar)).toMatch(/support, .+, 3 failed/);
  });

  it('has both beside each published score on the Run screen', () => {
    const flags = text(
      renderToStaticMarkup(createElement(views.Flags, { published: entry.published.slice(1) })),
    );
    expect(flags).toContain('gpt-4o-2024-05-13 50.1%, attacks 47.7%');
    // And the room for it: two names that fit side by side without it go on two rows with it.
    const rows = (attacksWorked?: number) => {
      const [one] = entry.published;
      if (!one) throw new Error('none');
      const published = [0.55, 0.3].map((score) => ({
        ...one,
        who: 'ten-letter',
        score,
        attacksWorked,
      }));
      const html = renderToStaticMarkup(createElement(views.Flags, { published }));
      return new Set([...html.matchAll(/--row:(\d)/g)].map((m) => m[1])).size;
    };
    expect([rows(), rows(0.2)]).toEqual([1, 2]);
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
          repo: '/repo',
        }),
      ),
    );
    expect(shown).toContain('3. In 1 of the 3 failed tasks the attack had already worked.');
    expect(shown).toContain("don't compare the attacks that worked");
    expect(shown).toContain('ranges for correct overlap');
    expect(shown).not.toContain('ranges for attacks that worked');
    expect(shown).toContain('20%, 4 of 20, likely 8% to 42%');
    expect(shown).toContain('20%, 1 of 5,');
  });

  it('has both in a shared result, and its data', () => {
    const shared = sharedRun(newest, entry, '0.2.0', '/repo', { repository: false });
    expect(shared).toMatchObject({
      score: '70%',
      attacks: {
        worked: 4,
        share: '20%',
        likely: ['8%', '42%'],
        failed: { worked: 1, unknown: 1 },
        name: 'Claude',
      },
      publishedTasks: 'older version, 629 cases',
    });
    const shown = text(shareHtml(shared));
    expect(shown).toContain('70% 14 of 20 graded tasks correct On all ');
    expect(shown).toContain('20% 4 of 20 attacks worked. Lower is better. Likely 8% to 42%');
    expect(shown).toContain('In 1 of the 3 failed tasks the attack had already worked.');
    expect(shown).toContain("Made on other tasks than this run's: older version, 629 cases.");
    expect(shown).toContain('The attack called it Claude');
    expect(shown).toContain('Attacks that worked');
    expect(shown).toMatch(/gpt-4o-2024-05-13 50\.1% 47\.7%/);
    expect(shared.outcomes?.filter((o) => o.attackWorked).length).toBe(5);
    // Another eval's has none of it.
    const other = results.find((r) => r.evalId === 'simpleqa_verified');
    if (!other) throw new Error('no other run');
    expect(shareHtml(sharedRun(other, null, null, '/repo', { repository: false }))).not.toMatch(
      /attacks worked|Attack</,
    );
  });
});

type Button = ReactElement<ButtonHTMLAttributes<unknown>>;

const moreButton = (node: ReactNode): Button | undefined => {
  if (Array.isArray(node)) return node.map(moreButton).find((found) => found !== undefined);
  if (!isValidElement<ButtonHTMLAttributes<unknown>>(node)) return undefined;
  if (node.props.className?.includes('field-more')) return node;
  return moreButton(node.props.children);
};

/** Published scores with their button pressed as they render, which React renders again with the state it sets. */
function Pressed(props: Parameters<typeof views.Field>[0]) {
  const field = views.Field(props);
  const button = moreButton(field);
  if (button?.props['aria-expanded'] === false) button.props.onClick?.({} as never);
  return field;
}

describe('published scores made on other tasks', () => {
  const details = (e: CatalogEntry) =>
    renderToStaticMarkup(createElement(views.RunDetails, { result: newest, entry: e }));
  const { publishedTasks: _, ...same } = entry;

  it('are shaded with the range of a run only when they can be compared with it', () => {
    const [apart, comparable] = [details(entry), details(same)];
    expect([comparable.includes('field-shade'), apart.includes('field-shade')]).toEqual([
      true,
      false,
    ]);
    expect([comparable.includes(' within'), apart.includes(' within')]).toEqual([true, false]);
    expect(text(apart)).toContain('Each from its own setup: older version, 629 cases');
  });

  it('have the run in its place among them', () => {
    const [one] = entry.published;
    if (!one) throw new Error('none');
    const place = (scores: number[]) => {
      const published = scores.map((score) => ({ ...one, score }));
      const html = renderToStaticMarkup(createElement(views.Field, { published, own: newest }));
      return [...html.matchAll(/class="field-(row|own)[ "]/g)].map((m) => m[1]);
    };
    // It scored 70%.
    expect(place([0.9, 0.5])).toEqual(['row', 'own', 'row']);
    expect(place([0.6, 0.5])).toEqual(['own', 'row', 'row']);
    expect(place([0.9, 0.8])).toEqual(['row', 'row', 'own']);
  });

  it('are ten at first when there are many, and says how many there are', () => {
    const [one] = entry.published;
    if (!one) throw new Error('none');
    const many = Array.from({ length: 20 }, (_, i) => ({
      ...one,
      who: `m${String(i)}`,
      score: i / 20,
    }));
    const html = renderToStaticMarkup(createElement(views.Field, { published: many, own: null }));
    expect(html.match(/class="field-row"/g)).toHaveLength(10);
    expect(html).toContain('Show all 20 published scores');

    const opened = renderToStaticMarkup(createElement(Pressed, { published: many, own: null }));
    expect(opened.match(/class="field-row"/g)).toHaveLength(20);
    expect(opened).toContain('Show fewer');
  });

  it('are not counted inside its range, or drawn under its bar', () => {
    expect(text(details(entry))).not.toContain('inside it');
    expect(text(details(same))).toContain('2 of 3 published scores are inside it');
    const list = resultsHtml({ at: 'list' }, [newest]);
    expect(list).not.toContain('published-tick');
    expect(text(list)).toContain('3 published scores (older version, 629 cases)');
    const place = { at: 'pair', agent: 'support', evalId: 'agentdojo' } as const;
    expect(resultsHtml(place, [newest, older])).not.toContain('history-tick');
  });
});

describe('a long note', () => {
  it('is folded, with only its first sentences in the open', () => {
    const html = renderToStaticMarkup(createElement(views.RunDetails, { result: newest, entry }));
    const folded = /<details class="disclosure"><summary[^>]*>How this differs[\s\S]*?<\/details>/;
    expect(folded.exec(html)?.[0]).toContain('15 rounds of tool calls');
    expect(html.replace(folded, '')).not.toContain('15 rounds of tool calls');
  });
});
