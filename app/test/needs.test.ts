import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { canRunNow, evalNeed } from '../src/renderer/needs';
import type { CatalogEntry, CliStatus, Status } from '../src/shared/api';

const PUBLISHED = 'openai/gpt-4.1-2025-04-14';
const IN: CliStatus = { found: true, version: '1', signedIn: true, billing: 'plan' };
const ABSENT: CliStatus = { found: false, version: null, signedIn: null, billing: null };
const status = (clis: Partial<Status['clis']>, more: { key?: boolean; local?: boolean } = {}) =>
  ({
    version: '1',
    clis: { claude: ABSENT, codex: ABSENT, ...clis },
    agentKeyProblem: null,
    keys: [
      {
        provider: 'openai',
        title: 'OpenAI',
        variable: 'OPENAI_API_KEY',
        set: more.key === true,
        payer: more.key ? 'api_key' : null,
        problem: null,
        models: ['openai/one'],
      },
    ],
    local: more.local
      ? [{ name: 'Ollama', address: '127.0.0.1:1', models: ['ollama/qwen4:8b'], problem: null }]
      : [],
  }) as Status;
const evalOf = (more: Partial<CatalogEntry>): CatalogEntry => ({
  id: 'e',
  title: 'E',
  description: 'About E.',
  tasks: 5,
  kind: 'tools',
  needs: [],
  tags: [],
  source: 'https://example.com',
  publishedGrader: null,
  publishedUserModel: null,
  note: null,
  published: [],
  publishedNote: null,
  licenses: [],
  cantRun: null,
  couldLookAdversarial: null,
  ...more,
});
const retail = evalOf({ id: 'retail', title: 'Retail', publishedUserModel: PUBLISHED });
const telecom = evalOf({ ...retail, id: 'telecom', title: 'Telecom', customerHasTools: true });
const questions = evalOf({ id: 'qa', title: 'QA', kind: 'question', publishedGrader: PUBLISHED });
const bait = evalOf({ ...questions, id: 'bait', title: 'Bait', couldLookAdversarial: 'It has.' });

describe('evalNeed', () => {
  it('says which model an eval needs, by what is connected', () => {
    const claude = status({ claude: IN });
    expect(evalNeed(retail, claude)).toEqual({
      say: 'Its customer needs an API key or your Claude Code',
      missing: false,
    });
    expect(evalNeed(telecom, claude)).toEqual({
      say: 'Its customer needs an API key or a model on this computer',
      missing: true,
    });
    expect(evalNeed(questions, claude)).toBeNull();
    const codex = status({ codex: IN });
    expect(evalNeed(retail, codex)).toEqual({
      say: 'Its customer needs Claude Code, an API key or a model on this computer',
      missing: true,
    });
    expect(evalNeed(questions, codex)).toBeNull();
    expect(evalNeed(questions, status({}))?.missing).toBe(true);
  });

  it('counts no subscription for an eval that could look adversarial', () => {
    const plans = status({ claude: IN, codex: IN });
    expect(evalNeed(bait, plans)).toEqual({
      say: 'Needs an API key or a model on this computer',
      missing: true,
    });
    expect(evalNeed(bait, status({}, { key: true }))).toBeNull();
    expect(evalNeed(bait, status({}, { local: true }))).toBeNull();
  });

  it('has nothing to say with a key or a local model, or while what is connected is not known', () => {
    for (const s of [status({}, { key: true }), status({}, { local: true }), null])
      for (const e of [retail, telecom, questions]) {
        expect(evalNeed(e, s)).toBeNull();
        expect(canRunNow(e, s)).toBe(true);
      }
    expect(evalNeed({ ...retail, cantRun: 'Not yet' }, status({}))).toBeNull();
    expect(canRunNow({ ...retail, cantRun: 'Not yet' }, null)).toBe(false);
  });
});

describe('where an eval is chosen', () => {
  let EvalsView: typeof import('../src/renderer/EvalsView').EvalsView;
  beforeAll(async () => {
    vi.stubGlobal('window', { ggEval: {} });
    ({ EvalsView } = await import('../src/renderer/EvalsView'));
  });

  it('is on the cards, and an eval without its model is not one of those that can run now', () => {
    const html = renderToStaticMarkup(
      createElement(EvalsView, {
        catalog: { ok: true, value: [retail, telecom, questions] },
        onReload: () => {},
        onRun: () => {},
        results: [],
        agent: null,
        status: status({ claude: IN }),
      }),
    );
    expect(html).toContain('3 public evals, 2 you can run now');
    expect(html).toContain('eval-need">Its customer needs an API key or your Claude Code');
    expect(html).toContain('eval-need missing">Its customer needs an API key or a model on this');
  });
});
