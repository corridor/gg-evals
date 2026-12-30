import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import type { AddHelpState } from '../src/renderer/proposal';
import type { Tried } from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
let TryAgent: typeof import('../src/renderer/TryAgent').TryAgent;
let AddHelpContext: typeof import('../src/renderer/proposal').AddHelpContext;
let TriedView: typeof import('../src/renderer/TryAgent').TriedView;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ AddHelpContext } = await import('../src/renderer/proposal'));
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
  failure: null,
  details: null,
};
const view = (more: Partial<Tried>) =>
  renderToStaticMarkup(createElement(TriedView, { tried: { ...tried, ...more } }));

describe('asking an agent a question', () => {
  it('says first what it runs and what that uses', () => {
    const form = (
      type: string,
      billing?: 'plan' | 'api_key' | null,
      model: string | null = null,
    ) => {
      const agent = { name: 'bot', type, about: null, model };
      const page = createElement(TryAgent, { repo: '/x', agent });
      const cli = { found: true, version: null, signedIn: true, billing: billing ?? null };
      const value = {
        ...{ version: '1', clis: { claude: cli, codex: cli }, agentKeyProblem: null },
        ...{ keys: [], local: [] },
      };
      const nothing = () => {};
      const state: AddHelpState = {
        ...{ status: billing === undefined ? null : { ok: true, value }, looked: { at: 'idle' } },
        ...{ saveError: null, onLook: nothing, onCancel: nothing },
        ...{ onDismiss: nothing, onSave: nothing, onAdded: nothing },
      };
      return said(renderToStaticMarkup(createElement(AddHelpContext, { value: state }, page)));
    };
    expect(form('python')).toContain("Runs your agent's own code on this computer");
    expect(form('command')).toContain("Runs your agent's own code on this computer");
    expect(form('http')).toContain("Sends your question to your agent's web address , where");
    expect(form('http')).not.toContain('on this computer');
    expect(form('claude-code', 'plan')).toContain(
      'Uses your Claude plan. Runs your Claude Code in a copy of the project, on the newest Sonnet.',
    );
    expect(form('claude-code', 'plan', 'claude-opus-9')).toContain('project, on claude-opus-9.');
    const onKey = form('claude-code', 'api_key');
    expect(onKey).toContain('the API key that Claude Code is signed in with, which costs money.');
    expect(onKey).not.toContain('plan');
    for (const billing of [undefined, null])
      expect(form('claude-code', billing)).toContain(
        'Uses your Claude plan, if that is how it is signed in. An API key costs money.',
      );
  });

  it('warns before it is asked of a key that it lacks', () => {
    const agent = { name: 'bot', type: 'python', about: null, model: null };
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY' };
    const form = (more: object) =>
      said(
        renderToStaticMarkup(createElement(TryAgent, { repo: '/x', agent: { ...agent, ...more } })),
      );
    expect(form({ missingKey })).toMatch(
      /OPENAI_API_KEY isn't set in your environment.* it won't be able to answer\./,
    );
    expect(form({})).not.toContain('OPENAI_API_KEY');
    const sent = { type: 'http', missingKey: { provider: null, variable: 'BOT_ENTRY' } };
    expect(form(sent)).toContain(
      "BOT_ENTRY in a header, but that isn't set in your environment, so it won't be able to answer.",
    );
  });

  it('shows the answer as text, how long it took and the models', () => {
    expect(view({})).toContain('I answer &lt;b&gt;questions&lt;/b&gt;.');
    expect(said(view({}))).toContain('Answered in 2.4 seconds by m-1, m-2.');
    expect(said(view({ models: [], cut: true }))).toContain(
      'Answered in 2.4 seconds. Only its start is shown.',
    );
  });

  it('shows why there is no answer, with what the agent printed', () => {
    const failure = { reason: 'It needs a key.', help: 'Set one.' };
    const shown = said(view({ answer: null, failure, details: 'KeyError' }));
    expect(shown).toMatch(/It needs a key\. +Set one\. +Full error KeyError/);
    expect(shown).not.toContain('Answered in');
  });
});
