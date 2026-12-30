import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { FirstScreen } from '../src/renderer/first/FirstScreen';
import {
  firstRun,
  isFirst,
  likelyAgents,
  type Moment,
  momentOf,
  starterEval,
} from '../src/renderer/first/moments';
import type { FirstProps } from '../src/renderer/first/use-first';
import { AddHelpContext, type AddHelpState, type Looked } from '../src/renderer/proposal';
import { NEW_DRAFT } from '../src/renderer/recent';
import type {
  CatalogEntry,
  FindResult,
  FoundAgent,
  Outcome,
  RunResult,
  Status,
} from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
});

const agent = (name: string, more: Partial<FoundAgent> = {}): FoundAgent => ({
  ...{ name, type: 'python', about: null, model: null, sure: true, ...more },
});
const ok = <T>(value: T): Outcome<T> => ({ ok: true, value });
const result = (more: Partial<FindResult>): FindResult => ({
  ...{ listed: [], found: [], outOfReach: [], problems: [], skipped: [], help: null, ...more },
});
const foundWith = (more: Partial<FindResult>): Outcome<FindResult> => ok(result(more));

const entry = (id: string, more: Partial<CatalogEntry> = {}): CatalogEntry => ({
  ...{ id, title: `Eval ${id}`, description: '', source: '', tasks: 1000, kind: 'question' },
  ...{ needs: [], tags: [], licenses: [], cantRun: null, publishedGrader: null },
  ...{ publishedUserModel: null, note: null, published: [], publishedNote: null },
  ...{ couldLookAdversarial: null, ...more },
});

const status = (signedIn: boolean): Status => {
  const cli = { found: signedIn, version: null, signedIn, billing: signedIn ? 'plan' : null };
  return {
    ...{ version: '1', clis: { claude: cli, codex: cli }, agentKeyProblem: null },
    ...{ keys: [], local: [] },
  } as Status;
};

const bot = agent('bot');
const maybe = agent('maybe', { sure: false });

it('is only for someone who has yet to run anything', () => {
  const none = { results: ok([]), listed: 0, ranHere: false, chosen: null, left: false };
  const runs = ok([{}] as RunResult[]);
  expect(isFirst(none)).toBe(true);
  expect(isFirst({ ...none, listed: 1 })).toBe(true);
  expect(isFirst({ ...none, listed: 1, results: runs })).toBe(false);
  expect(isFirst({ ...none, listed: 1, ranHere: true })).toBe(false);
  // With saved agents, the usual screen isn't held back until the runs are read.
  expect(isFirst({ ...none, listed: 1, results: null })).toBe(false);
  expect(isFirst({ ...none, listed: 1, left: true })).toBe(false);
});

it('sends an eval that takes more choices to the screen that has them, once there is an agent', () => {
  const none = { results: ok([]), listed: 1, ranHere: false, chosen: null, left: false };
  const customer = entry('customer', { publishedUserModel: 'x/y' });
  expect(isFirst({ ...none, chosen: entry('web', { needs: ['web'] as never }) })).toBe(true);
  expect(isFirst({ ...none, chosen: customer })).toBe(false);
  expect(isFirst({ ...none, chosen: customer, listed: 0 })).toBe(true);
  expect(
    isFirst({ ...none, chosen: entry('attack', { couldLookAdversarial: 'It attacks.' }) }),
  ).toBe(false);
});

it('goes from the folder to the agent, and from there to the run', () => {
  const at = (more: Partial<Parameters<typeof momentOf>[0]>) =>
    momentOf({
      ...{ starting: false, repo: '/x', found: foundWith({}), finding: null, looked: 'idle' },
      ...{ agent: null, kept: null, choosing: false, ...more },
    });
  const found = foundWith({ found: [bot] });
  expect(at({ repo: null, found: null })).toBe('folder');
  expect(at({ found: null, finding: 'open' })).toBe('reading');
  expect(at({})).toBe('none');
  expect(at({ found })).toBe('unsure');
  expect(at({ found, looked: 'done' })).toBe('helped');
  expect(at({ found, agent: bot })).toBe('found');
  const listed = foundWith({ listed: [bot] });
  expect(at({ found: listed, agent: bot })).toBe('ready');
  expect(at({ found: listed, agent: bot, choosing: true })).toBe('found');
});

it('is ready only once the folder was read again with the saved agent in it', () => {
  const at = (found: Outcome<FindResult>, finding: 'saved' | null) =>
    momentOf({
      ...{ starting: false, repo: '/x', found, finding, looked: 'idle' },
      ...{ agent: bot, kept: bot, choosing: false },
    });
  const broken = { ok: false as const, reason: 'engine' as const, error: 'It broke.' };
  expect(at(foundWith({ found: [bot] }), 'saved')).toBe('saved');
  expect(at(broken, null)).toBe('unlisted');
  expect(at(broken, 'saved')).toBe('saved');
  expect(at(foundWith({}), null)).toBe('unlisted');
  expect(at(foundWith({ listed: [bot] }), null)).toBe('ready');
});

it('is about a saved agent before one that was found, and never one that may not be theirs', () => {
  const saved = agent('saved', { sure: undefined });
  expect(likelyAgents(result({ listed: [saved], found: [maybe, bot] }))).toEqual([saved, bot]);
});

it('runs an eval that needs nothing more', () => {
  const plain = entry('plain');
  const others = [
    entry('tools', { kind: 'tools' }),
    entry('docker', { needs: ['docker'] as never }),
    entry('attack', { couldLookAdversarial: 'It attacks.' }),
    entry('broken', { cantRun: 'It is gone.' }),
    entry('customer', { publishedUserModel: 'x/y' }),
  ];
  expect(starterEval([...others, plain])).toBe(plain);
  expect(starterEval(others)).toBeNull();
});

it('waits for a model to grade it', () => {
  expect(firstRun(bot, entry('q'), status(true)).blocked).toBe(false);
  expect(firstRun(bot, entry('q'), status(false)).blocked).toBe(true);
  expect(firstRun(bot, entry('q'), null).blocked).toBe(true);
});

describe('the screen', () => {
  const screen = (more: Partial<FirstProps>, looked: Looked = { at: 'idle' }) => {
    const nothing = () => {};
    const soon = () => Promise.resolve();
    const props: FirstProps = {
      ...{ starting: false, repo: '/x', recent: [], onOpenRepo: nothing, onChooseRepo: nothing },
      ...{ found: foundWith({}), finding: null, onFindAgain: nothing, onAgents: nothing },
      ...{ onAdd: () => Promise.resolve(null), agents: [], onReloadCatalog: nothing },
      ...{ catalog: ok([entry('q')]), choice: { agent: null, evalId: null }, onChoice: nothing },
      ...{ draft: NEW_DRAFT, onDraft: nothing, results: [], suggestions: null, asking: false },
      ...{ onSuggest: nothing, status: ok(status(true)), checking: false, onCheck: nothing },
      ...{ onPoll: soon, onConnected: soon, guideAsked: false, onGuideAsked: nothing },
      ...{ running: false, onShowRunning: nothing, onStart: nothing, onCanStart: nothing },
      ...{ onEveryChoice: nothing, kept: null, ...more },
    };
    const state: AddHelpState = {
      ...{ status: ok(status(true)), looked, saveError: null, onLook: nothing },
      ...{ onCancel: nothing, onDismiss: nothing, onSave: nothing },
    };
    const page = createElement(FirstScreen, props);
    return renderToStaticMarkup(createElement(AddHelpContext, { value: state }, page));
  };
  /** The main buttons that are in view. */
  const main = (html: string) =>
    html.replace(/<details.*?<\/details>/g, '').match(/<button[^>]*class="go[ "][^>]*>/g) ?? [];

  const help = { prompt: 'Find it', example: 'agents: []' };
  const ready = { found: foundWith({ listed: [bot] }) };
  const proposal = {
    ...{ id: '1', reason: 'It is there.', agents: [bot], addition: 'agents:' },
    ...{ file: { path: 'wrapper.py', text: 'def answer(question)' }, leftOut: false },
  };
  const proposed: Looked = { at: 'done', outcome: ok(proposal) };

  it('has one main button at each moment, which can be pressed', () => {
    const moments: [Moment, Partial<FirstProps>, Looked?][] = [
      ['folder', { repo: null, found: null }],
      ['none', { found: foundWith({ help }) }],
      ['unsure', { found: foundWith({ found: [maybe], help }) }],
      ['found', { found: foundWith({ found: [bot] }) }],
      ['found', { found: foundWith({ found: [bot, agent('other')] }) }],
      ['helped', { found: foundWith({ help }) }, proposed],
      ['ready', ready],
    ];
    for (const [moment, props, looked] of moments) {
      const buttons = main(screen(props, looked));
      expect(buttons, moment).toHaveLength(1);
      expect(buttons[0], moment).not.toContain('disabled');
    }
  });

  it('offers each of several agents, with the first chosen', () => {
    const html = screen({ found: foundWith({ found: [bot, agent('other')] }) });
    const radios = html.match(/<input type="radio"[^>]*>/g) ?? [];
    expect(radios.map((r) => r.includes('checked'))).toEqual([true, false]);
  });

  it('shows the code that Claude Code wrote before it is saved', () => {
    expect(screen({ found: foundWith({ help }) }, proposed)).toContain('def answer(question)');
  });

  it('says what runs, who pays and which key is missing before the run starts', () => {
    expect(screen(ready)).toContain('own code</strong>');
    expect(screen(ready)).toContain('on your Claude plan');
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY' };
    const without = screen({ found: foundWith({ listed: [agent('bot', { missingKey })] }) });
    expect(without).toContain('OPENAI_API_KEY');
    // It may get the key in a way that gg-eval doesn't see.
    expect(main(without)[0]).not.toContain('disabled');
  });

  it("can't start while another run is going, or with nothing to grade it", () => {
    expect(main(screen({ ...ready, running: true }))[0]).toContain('disabled');
    expect(main(screen({ ...ready, status: ok(status(false)) }))[0]).toContain('disabled');
  });

  it('keeps the eval that was chosen, from the folder to the run', () => {
    const chosen = {
      catalog: ok([entry('q'), entry('web', { needs: ['web'] as never })]),
      choice: { agent: null, evalId: 'web' },
    };
    for (const more of [{ repo: null, found: null }, { found: foundWith({ found: [bot] }) }, ready])
      expect(screen({ ...chosen, ...more })).toContain('Eval web');
    expect(screen({ ...chosen, ...ready })).not.toContain('Eval q');
  });

  it("can't start before the saved agent is read, and offers to read it again when that fails", () => {
    const wait = screen({ found: foundWith({ found: [bot] }), kept: bot, finding: 'saved' });
    expect(main(wait)).toHaveLength(0);
    const broken = { ok: false as const, reason: 'engine' as const, error: 'It broke.' };
    const lost = screen({ found: broken, kept: bot });
    expect(lost).toContain('It broke.');
    expect(main(lost)).toHaveLength(1);
  });

  it('shows how to connect a model when that was asked for', () => {
    const found = foundWith({ found: [bot] });
    expect(screen({ found })).not.toContain('Connect a model');
    expect(screen({ found, guideAsked: true })).toContain('Connect a model');
  });

  it('says when the evals could not be read', () => {
    const catalog = { ok: false as const, reason: 'engine' as const, error: 'It broke.' };
    expect(screen({ ...ready, catalog })).toContain('It broke.');
  });
});
