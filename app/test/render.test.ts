import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import type { CatalogEntry, RunResult } from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
let RunDetails: typeof import('../src/renderer/RunDetails').RunDetails;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ RunDetails } = await import('../src/renderer/RunDetails'));
});

const tau2: RunResult = {
  evalId: 'tau2_retail',
  agent: 'support',
  when: '2026-12-20T10:00:00+00:00',
  scores: [
    { name: 'correct', count: 3 },
    { name: 'incorrect', count: 2 },
  ],
  graded: 5,
  likely: [0.23, 0.88],
  errors: [],
  grader: null,
  publishedGrader: null,
  userModel: 'anthropic/claude-haiku-5-5',
  publishedUserModel: 'openai/gpt-4.1-2025-04-14',
  note: null,
  agentTokens: null,
  graderTokens: null,
  userTokens: 209365,
  fullRunTokens: 4773522,
  evalTasks: 114,
  log: '/repo/.gg-eval/logs/x.eval',
};

const entry: CatalogEntry = {
  id: 'tau2_retail',
  title: 'τ²-bench retail',
  description: '',
  source: 'https://github.com/sierra-research/tau2-bench',
  tasks: 114,
  kind: 'tools',
  needs: [],
  tags: [],
  licenses: ['MIT'],
  cantRun: null,
  publishedGrader: null,
  publishedUserModel: 'openai/gpt-4.1-2025-04-14',
  note: null,
  published: [
    {
      who: 'GPT-5',
      score: 0.8158,
      setup: 'tasks 0.1.3; customer GPT-4.1; run by Sierra',
      source: 'https://github.com/sierra-research/tau2-bench',
      readOn: '2026-12-20',
      also: null,
    },
    {
      who: 'Claude-Sonnet-4.5',
      score: 0.862,
      setup: 'self-reported, unverified',
      source: 'https://github.com/sierra-research/tau2-bench',
      readOn: '2026-12-20',
      also: null,
    },
  ],
  publishedNote: 'Scores move with the model that plays the customer.',
};

const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

describe('RunDetails', () => {
  it('shows a run with no grader and a customer without printing null', () => {
    const html = renderToStaticMarkup(createElement(RunDetails, { result: tau2, entry }));
    const shown = text(html);
    expect(shown).not.toMatch(/\bnull\b|undefined|NaN/);
    expect(shown).toContain('Checked by the eval itself');
    expect(shown).toContain('Customer model anthropic/claude-haiku-5-5');
    expect(shown).toContain('Published customer openai/gpt-4.1-2025-04-14');
    expect(shown).toContain('customer 209,365');
    expect(shown).toContain('for the customer');
    expect(shown).not.toContain('Grader');
  });

  it('lists published scores best first, with the caption and the note once', () => {
    const shown = text(renderToStaticMarkup(createElement(RunDetails, { result: tau2, entry })));
    expect(shown.indexOf('Claude-Sonnet-4.5')).toBeLessThan(shown.indexOf('GPT-5 '));
    expect(shown.match(/each from its own setup/g)).toHaveLength(1);
    expect(shown.match(/Scores move with the model/g)).toHaveLength(1);
    expect(shown).not.toMatch(/\bbeat|\bbetter than|\brank/i);
  });

  it('shows no published list for an eval without published scores', () => {
    const html = renderToStaticMarkup(
      createElement(RunDetails, { result: tau2, entry: { ...entry, published: [] } }),
    );
    expect(html).not.toContain('published-list');
    expect(html).not.toContain('Scores move with the model');
  });
});
