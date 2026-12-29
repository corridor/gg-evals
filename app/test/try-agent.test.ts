import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import type { Tried } from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
let TryAgent: typeof import('../src/renderer/TryAgent').TryAgent;
let TriedView: typeof import('../src/renderer/TryAgent').TriedView;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ TryAgent, TriedView } = await import('../src/renderer/TryAgent'));
});

const said = (html: string) =>
  html
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, ' ');

const tried: Tried = {
  answer: 'I answer <b>questions</b>.',
  cut: false,
  seconds: 2.42,
  models: ['m-1', 'm-2'],
  said: null,
  details: null,
};
const view = (more: Partial<Tried>) =>
  renderToStaticMarkup(createElement(TriedView, { tried: { ...tried, ...more } }));

describe('asking an agent a question', () => {
  it('says first what it runs and what that uses', () => {
    const form = (type: string) => {
      const agent = { name: 'bot', type, about: null, model: null };
      return said(renderToStaticMarkup(createElement(TryAgent, { repo: '/x', agent })));
    };
    expect(form('python')).toContain("runs your agent's own code on this computer");
    expect(form('claude-code')).toContain('uses your Claude plan');
  });

  it('shows the answer as text, how long it took and the models', () => {
    expect(view({})).toContain('I answer &lt;b&gt;questions&lt;/b&gt;.');
    expect(said(view({}))).toContain('Answered in 2.4 seconds by m-1, m-2.');
    expect(said(view({ models: [], cut: true }))).toContain(
      'Answered in 2.4 seconds. Only its start is shown.',
    );
  });

  it('shows why there is no answer, with what the agent printed', () => {
    const shown = said(view({ answer: null, said: 'It needs a key.', details: 'KeyError' }));
    expect(shown).toContain('It needs a key.');
    expect(shown).toMatch(/What it printed KeyError/);
    expect(shown).not.toContain('Answered in');
  });
});
