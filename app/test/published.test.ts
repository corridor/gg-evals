import { describe, expect, it } from 'vitest';
import { tokensText } from '../src/renderer/format';
import {
  bestFirst,
  countWithin,
  groupMarks,
  placeFlags,
  publishedPercent,
  reach,
  readOnText,
} from '../src/renderer/published';
import { customerModelProblem, type PublishedScore, type RunResult } from '../src/shared/api';

const at = (who: string, score: number, also: string | null = null): PublishedScore => ({
  who,
  score,
  setup: 'no tools',
  source: 'https://example.com/paper',
  readOn: '2026-12-20',
  also,
});

// BrowseComp as the catalog has it: three high, one in the middle, three near zero.
const browseComp = [
  at('GPT-5.6 Sol Ultra', 0.922),
  at('GPT-5.6 Sol', 0.904),
  at('GPT-5.5', 0.844),
  at('Deep Research', 0.515),
  at('OpenAI o1', 0.099),
  at('GPT-4o w/ browsing', 0.019),
  at('GPT-4o', 0.006),
];

// τ² telecom: four above 92%.
const telecom = [
  at('Qwen3-Max-Thinking', 0.9825),
  at('Qwen3.5-397B-A17B', 0.9781),
  at('GPT-5', 0.9583),
  at('Claude Opus 4.5', 0.9232),
  at('GPT-5.2', 0.5724),
  at('GPT-4.1', 0.34),
];

describe('bestFirst', () => {
  it('puts the highest first, whatever order the engine gave', () => {
    const sorted = bestFirst([at('a', 0.5), at('b', 0.72), at('c', 0.1)]);
    expect(sorted.map((s) => s.who)).toEqual(['b', 'a', 'c']);
  });

  it('keeps the engine order between equal scores', () => {
    expect(bestFirst([at('x', 0.102), at('y', 0.102)]).map((s) => s.who)).toEqual(['x', 'y']);
  });
});

describe('groupMarks', () => {
  it('gives each mark its own group when they are far apart', () => {
    const groups = groupMarks(bestFirst([at('a', 0.2), at('b', 0.5), at('c', 0.9)]));
    expect(groups.map((g) => g.members)).toEqual([[0], [1], [2]]);
  });

  it('groups marks too close to point at, so one hover lists them all', () => {
    const groups = groupMarks(bestFirst(browseComp));
    expect(groups.map((g) => g.members)).toEqual([[0, 1], [2], [3], [4], [5, 6]]);
    expect(groups[0]).toMatchObject({ low: 0.904, high: 0.922 });
    expect(groups.at(-1)).toMatchObject({ low: 0.006, high: 0.019 });
  });

  it('keeps every mark in exactly one group', () => {
    for (const scores of [browseComp, telecom]) {
      const members = groupMarks(bestFirst(scores)).flatMap((g) => g.members);
      expect(members.sort((a, b) => a - b)).toEqual(scores.map((_, i) => i));
    }
  });

  it('splits a long run of close marks rather than making one group across the bar', () => {
    const steady = Array.from({ length: 30 }, (_, i) => at(String(i), i * 0.02));
    for (const g of groupMarks(bestFirst(steady))) expect(g.high - g.low).toBeLessThanOrEqual(0.03);
  });

  it('groups the top of τ² telecom without swallowing the rest', () => {
    const groups = groupMarks(bestFirst(telecom));
    expect(groups.map((g) => g.members.length)).toEqual([3, 1, 1, 1]);
    // The highest group's span stays within the gap.
    expect((groups[0]?.high ?? 0) - (groups[0]?.low ?? 0)).toBeLessThanOrEqual(0.03);
  });

  it('puts the same score twice in one group, and keeps scores on the bar', () => {
    const groups = groupMarks(bestFirst([at('a', 0.102), at('b', 0.102), at('c', 1.4)]));
    expect(groups.map((g) => g.members)).toEqual([[0], [1, 2]]);
    expect(groups[0]?.high).toBe(1);
  });

  it('has nothing to draw for no scores', () => {
    expect(groupMarks([])).toEqual([]);
  });
});

describe('published text', () => {
  it('shows a tenth of a percent where the score has one', () => {
    expect(publishedPercent(0.006)).toBe('0.6%');
    expect(publishedPercent(0.553)).toBe('55.3%');
    expect(publishedPercent(0.75)).toBe('75%');
    expect(publishedPercent(0.9825)).toBe('98.3%');
    expect(publishedPercent(1)).toBe('100%');
  });

  it('says when the source was read, the same day in any time zone', () => {
    expect(readOnText('2026-12-20')).toMatch(/^Read .*20.*2026$/);
  });
});

describe('customerModelProblem', () => {
  it('takes PROVIDER/MODEL names', () => {
    for (const name of [
      'openai/gpt-4.1-2025-04-14',
      'claude-code/claude-sonnet-5-5',
      'openrouter/meta-llama/llama-3.1-70b-instruct',
      'bedrock/anthropic.claude-3-5-sonnet-20240620-v1:0',
    ]) {
      expect(customerModelProblem(name)).toBeNull();
    }
  });

  it('says what is wrong with anything else', () => {
    expect(customerModelProblem('')).toMatch(/Enter the model/);
    expect(customerModelProblem('gpt-4.1')).toMatch(/PROVIDER\/MODEL/);
    expect(customerModelProblem('codex/gpt-6.1-terra')).toMatch(/Codex can't play the customer/);
    expect(customerModelProblem('gg-login/claude-sonnet-5-5')).toMatch(/now, so this is called/);
    expect(customerModelProblem('claude-code/a b')).toMatch(/claude-code\/MODEL/);
    expect(customerModelProblem('openai/gpt 4')).toMatch(/PROVIDER\/MODEL/);
    expect(customerModelProblem('--full/x')).toMatch(/PROVIDER\/MODEL/);
    expect(customerModelProblem(`a/${'b'.repeat(250)}`)).toMatch(/too long/);
  });
});

describe('tokensText', () => {
  const run = (more: Partial<RunResult>): RunResult => ({
    evalId: 'tau2_retail',
    agent: 'support',
    when: '2026-12-20T10:00:00+00:00',
    scores: [],
    graded: 0,
    likely: null,
    errors: [],
    grader: null,
    publishedGrader: null,
    userModel: null,
    publishedUserModel: null,
    note: null,
    agentTokens: null,
    graderTokens: null,
    userTokens: null,
    fullRunTokens: null,
    tasks: null,
    evalTasks: 114,
    agentType: null,
    agentModel: null,
    evalVersion: null,
    ggEvalVersion: null,
    agentOn: null,
    runOn: null,
    paidBy: { agent: null, grader: null, customer: null },
    log: '/l',
    ...more,
  });

  it("shows the customer's tokens for an eval with a customer and no grader", () => {
    expect(tokensText(run({ userModel: 'openai/gpt-4.1', userTokens: 41873 }))).toBe(
      'Agent not reported, customer 41,873',
    );
  });

  it("shows the grader's tokens otherwise", () => {
    expect(
      tokensText(run({ grader: 'claude-code/sonnet', graderTokens: 5, agentTokens: 1200 })),
    ).toBe('Agent 1,200, grader 5');
  });

  it('never says null when there is neither grader nor customer', () => {
    expect(tokensText(run({}))).toBe('Agent not reported');
  });
});

describe('reach', () => {
  it('stops halfway to the groups beside it, so no two places to point at overlap', () => {
    // τ² retail, whose groups are closer than the ticks' own margin on a short bar.
    const groups = groupMarks(
      [0.862, 0.8443, 0.8158, 0.7961, 0.75, 0.614].map((score) => at('A', score)),
    );
    const places = groups.map((_, i) => reach(groups, i));
    expect(places[0]?.to).toBe(1);
    expect(places.at(-1)?.from).toBe(0);
    for (let i = 1; i < places.length; i++) {
      expect(places[i]?.to).toBe(places[i - 1]?.from);
      expect(places[i]?.to).toBeGreaterThan(groups[i]?.high ?? 1);
    }
  });
});

describe('a run among the published scores', () => {
  const sorted = [0.9, 0.6, 0.6, 0.3].map((score) => at('A', score));

  it('counts the ones inside its likely range, the ends too', () => {
    expect(countWithin(sorted, [0.3, 0.6])).toBe(3);
    expect(countWithin(sorted, [0.91, 1])).toBe(0);
  });
});

describe('placeFlags', () => {
  it('names far marks in the first row, and turns a name that would pass the end', () => {
    expect(placeFlags([0.95, 0.5, 0.1], [0.2, 0.2, 0.2], 3)).toEqual([
      { index: 1, row: 0, side: 'right' },
      { index: 2, row: 0, side: 'right' },
      { index: 0, row: 0, side: 'left' },
    ]);
  });

  // τ² telecom's: four close together at the top end.
  const scores = [0.9825, 0.9781, 0.9583, 0.9232, 0.5724, 0.34];
  const widths = [0.3, 0.29, 0.14, 0.26, 0.16, 0.16];

  it('never lets two names overlap, or a line cross a name', () => {
    const placed = placeFlags(scores, widths, 6).map((f) => {
      const x = scores[f.index] ?? 0;
      const w = widths[f.index] ?? 0;
      return { ...f, x, from: f.side === 'right' ? x : x - w, to: f.side === 'right' ? x + w : x };
    });
    expect(placed).toHaveLength(6);
    for (const a of placed) {
      for (const b of placed) {
        if (a === b) continue;
        if (a.row === b.row) expect(a.to < b.from || b.to < a.from).toBe(true);
        if (a.row > b.row) expect(a.x <= b.from || a.x >= b.to).toBe(true);
      }
    }
  });

  it('names the top score when the one before it would cover its line, as in τ² retail', () => {
    expect(placeFlags([0.862, 0.816, 0.614], [0.3, 0.14, 0.25], 4)).toHaveLength(3);
  });

  it('leaves room between two names in a row, as BrowseComp needs in a narrow window', () => {
    // Without it, OpenAI o1's name would end 0.0035 before Deep Research's starts.
    const all = [0.922, 0.904, 0.844, 0.515, 0.099, 0.019, 0.006];
    const widths = [0.2875, 0.2125, 0.1625, 0.2375, 0.175, 0.2875, 0.1375];
    const placed = placeFlags(all, widths, 4).map(({ index, row, side }) => {
      const [x, w] = [all[index] ?? 0, widths[index] ?? 0];
      return { row, from: side === 'right' ? x : x - w, to: side === 'right' ? x + w : x };
    });
    expect(placed).toHaveLength(7);
    for (const a of placed)
      for (const b of placed)
        if (a.row === b.row && a.from < b.from) expect(b.from - a.to).toBeGreaterThan(0.03);
  });

  it('leaves a mark without a name when the rows are full', () => {
    expect(placeFlags(scores, widths, 2).length).toBeLessThan(6);
  });
});
