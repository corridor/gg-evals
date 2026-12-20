import { describe, expect, it } from 'vitest';
import { tokensText } from '../src/renderer/format';
import {
  bestFirst,
  countWithin,
  groupMarks,
  placeAmong,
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
      'openrouter/meta-llama/llama-3.1-70b-instruct',
      'bedrock/anthropic.claude-3-5-sonnet-20240620-v1:0',
    ]) {
      expect(customerModelProblem(name)).toBeNull();
    }
  });

  it('says what is wrong with anything else', () => {
    expect(customerModelProblem('')).toMatch(/Enter the model/);
    expect(customerModelProblem('gpt-4.1')).toMatch(/PROVIDER\/MODEL/);
    expect(customerModelProblem('gg-login/claude-sonnet-5-5')).toMatch(/gg-login can't/);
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
    evalTasks: 114,
    log: '/l',
    ...more,
  });

  it("shows the customer's tokens for an eval with a customer and no grader", () => {
    expect(tokensText(run({ userModel: 'openai/gpt-4.1', userTokens: 41873 }))).toBe(
      'Agent not reported, customer 41,873',
    );
  });

  it("shows the grader's tokens otherwise", () => {
    expect(tokensText(run({ grader: 'gg-login/claude', graderTokens: 5, agentTokens: 1200 }))).toBe(
      'Agent 1,200, grader 5',
    );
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

  it('goes before the first that is not above it', () => {
    expect(placeAmong(sorted, 0.95)).toBe(0);
    expect(placeAmong(sorted, 0.6)).toBe(1);
    expect(placeAmong(sorted, 0.5)).toBe(3);
    expect(placeAmong(sorted, 0.1)).toBe(4);
    expect(placeAmong([], 0.1)).toBe(0);
  });

  it('counts the ones inside its likely range, the ends too', () => {
    expect(countWithin(sorted, [0.3, 0.6])).toBe(3);
    expect(countWithin(sorted, [0.91, 1])).toBe(0);
  });
});
