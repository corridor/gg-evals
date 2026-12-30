import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { FirstScreen } from '../src/renderer/first/FirstScreen';
import {
  type Asked,
  firstRun,
  isFirst,
  type Moment,
  momentOf,
  starterEval,
  stepsLeft,
} from '../src/renderer/first/moments';
import type { FirstProps } from '../src/renderer/first/use-first';
import { FIRST_VERSIONS, type FirstVersion, versionFrom } from '../src/renderer/first/version';
import { AddHelpContext, type AddHelpState, type Looked } from '../src/renderer/proposal';
import type {
  CatalogEntry,
  FindResult,
  FoundAgent,
  Outcome,
  RunResult,
  Status,
  Tried,
} from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
});

const agent = (name: string, more: Partial<FoundAgent> = {}): FoundAgent => ({
  ...{ name, type: 'python', about: null, model: null, sure: true, ...more },
});
const ok = <T>(value: T): Outcome<T> => ({ ok: true, value });
const foundWith = (more: Partial<FindResult>): Outcome<FindResult> =>
  ok({ listed: [], found: [], outOfReach: [], problems: [], skipped: [], help: null, ...more });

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

const tried = (answer: string | null): Outcome<Tried> =>
  ok({
    ...{ answer, cut: false, seconds: 1, models: [], details: null },
    failure: answer === null ? { reason: 'It broke.', fix: null } : null,
  } as unknown as Tried);

describe('which first screen is shown', () => {
  it('goes by the address, then by the environment, and is none for anything else', () => {
    expect(versionFrom('?first=b', 'a')).toBe('b');
    expect(versionFrom('', 'c')).toBe('c');
    expect(versionFrom('?first=d')).toBeNull();
    expect(versionFrom('')).toBeNull();
  });

  it('is only for someone who has yet to run anything', () => {
    const none = { results: ok([]), listed: 0, ranHere: false, evalId: null, left: false };
    const runs = ok([{}] as RunResult[]);
    expect(isFirst(none)).toBe(true);
    expect(isFirst({ ...none, listed: 1 })).toBe(true);
    expect(isFirst({ ...none, listed: 1, results: runs })).toBe(false);
    // With saved agents, the usual screen isn't held back until the runs are read.
    expect(isFirst({ ...none, listed: 1, results: null })).toBe(false);
    expect(isFirst({ ...none, listed: 1, evalId: 'x' })).toBe(false);
    expect(isFirst({ ...none, listed: 1, left: true })).toBe(false);
  });
});

describe('what is next', () => {
  const at = (more: Partial<Parameters<typeof momentOf>[0]>) =>
    momentOf({
      ...{ starting: false, repo: '/x', found: foundWith({}), finding: null, looked: 'idle' },
      ...{ agent: null, saved: false, choosing: false, asked: false, ...more },
    });

  it('goes from the folder to the agent, the question and the run', () => {
    const bot = agent('bot');
    const found = foundWith({ found: [bot] });
    expect(at({ repo: null, found: null })).toBe('folder');
    expect(at({ found: null, finding: 'open' as never })).toBe('reading');
    expect(at({})).toBe('none');
    expect(at({ found })).toBe('unsure');
    expect(at({ found, looked: 'done' })).toBe('helped');
    expect(at({ found, agent: bot })).toBe('found');
    expect(at({ found, agent: bot, saved: true })).toBe('ask');
    expect(at({ found, agent: bot, saved: true, asked: true })).toBe('ready');
    expect(at({ found, agent: bot, saved: true, asked: true, choosing: true })).toBe('found');
  });

  it('saves before it asks, and asks before it runs', () => {
    expect(stepsLeft(false, false)).toEqual(['save', 'ask', 'run']);
    expect(stepsLeft(false, false, 'save')).toEqual(['save']);
    expect(stepsLeft(true, false, 'ask')).toEqual(['ask']);
    expect(stepsLeft(true, true)).toEqual(['run']);
    expect(stepsLeft(true, true, 'ask')).toEqual(['ask']);
  });
});

describe('the first run', () => {
  it('is of an eval that needs nothing more', () => {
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
    expect(firstRun(agent('bot'), entry('q'), status(true)).blocked).toBe(false);
    expect(firstRun(agent('bot'), entry('q'), status(false)).blocked).toBe(true);
    expect(firstRun(agent('bot'), entry('q'), null).blocked).toBe(true);
  });
});

describe.each(FIRST_VERSIONS)('version %s', (version) => {
  const screen = (more: Partial<FirstProps>, looked: Looked = { at: 'idle' }) => {
    const nothing = () => {};
    const props: FirstProps = {
      ...{ starting: false, repo: '/x', recent: [], onOpenRepo: nothing, onChooseRepo: nothing },
      ...{ found: foundWith({}), finding: null, onFindAgain: nothing, onAgents: nothing },
      ...{ onAdd: () => Promise.resolve(null), agents: [], onReloadCatalog: nothing },
      ...{ catalog: ok([entry('q')]), choice: { agent: null, evalId: null }, onChoice: nothing },
      ...{ draft: {} as never, onDraft: nothing, results: [], suggestions: null, asking: false },
      ...{ onSuggest: nothing, status: ok(status(true)), checking: false, onCheck: nothing },
      ...{ onPoll: () => Promise.resolve(), onConnected: nothing, guideAsked: false },
      ...{ onGuideAsked: nothing, running: false, onShowRunning: nothing, onStart: nothing },
      ...{ onCanStart: nothing, asked: {}, onAsked: nothing, onEveryChoice: nothing, ...more },
    } as FirstProps;
    const state: AddHelpState = {
      ...{ status: ok(status(true)), looked, saveError: null, onLook: nothing },
      ...{ onCancel: nothing, onDismiss: nothing, onSave: nothing },
    };
    return renderToStaticMarkup(
      createElement(
        AddHelpContext,
        { value: state },
        createElement(FirstScreen, { version, ...props }),
      ),
    );
  };
  const bot = agent('bot');
  const help = { prompt: 'Find it', example: 'agents: []' };
  const listed = foundWith({ listed: [bot] });
  const asked = (answer: string | null): Record<string, Asked> => ({
    bot: { question: '', outcome: tried(answer) },
  });
  const MOMENTS: [Moment, Partial<FirstProps>, Looked?][] = [
    ['folder', { repo: null, found: null }],
    ['unsure', { found: foundWith({ found: [agent('maybe', { sure: false })], help }) }],
    ['found', { found: foundWith({ found: [bot] }) }],
    ['found', { found: foundWith({ found: [bot, agent('other')] }) }],
    ['ask', { found: listed }],
    ['ask', { found: listed, asked: asked(null) }],
    ['ready', { found: listed, asked: asked('Hello') }],
    [
      'helped',
      { found: foundWith({ help }) },
      {
        at: 'done',
        outcome: ok({
          ...{ id: '1', reason: 'It is there.', agents: [bot], addition: 'agents:', file: null },
          leftOut: false,
        }),
      },
    ],
  ];

  it('has one main button at each moment, which can be pressed', () => {
    for (const [moment, props, looked] of MOMENTS) {
      const open = screen(props, looked).replace(/<details.*?<\/details>/g, '');
      const main = open.match(/<button[^>]*class="go[ "][^>]*>/g) ?? [];
      expect(main, moment).toHaveLength(1);
      expect(main[0], moment).not.toContain('disabled');
    }
  });

  it('offers each of several agents, with the first chosen', () => {
    const html = screen({ found: foundWith({ found: [bot, agent('other')] }) });
    const radios = html.match(/<input type="radio"[^>]*>/g) ?? [];
    expect(radios.map((r) => r.includes('checked'))).toEqual([true, false]);
  });

  it('shows what the agent answered, or why it did not', () => {
    expect(screen({ found: listed, asked: asked('Hello from the bot') })).toContain(
      'Hello from the bot',
    );
    expect(screen({ found: listed, asked: asked(null) })).toContain('It broke.');
  });

  it('says what runs and who pays before the button that asks', () => {
    const before: Record<FirstVersion, Partial<FirstProps>> = {
      a: { found: foundWith({ found: [bot] }) },
      b: { found: listed },
      c: { found: foundWith({ found: [bot] }) },
    };
    expect(screen(before[version])).toContain('own code</strong>');
  });

  it("can't start while another run is going, or with nothing to grade it", () => {
    const ready = { found: listed, asked: asked('Hello') };
    const start = (more: Partial<FirstProps>) =>
      screen({ ...ready, ...more }).match(/<button[^>]*class="go"[^>]*>/)?.[0];
    expect(start({ running: true })).toContain('disabled');
    expect(start({ status: ok(status(false)) })).toContain('disabled');
  });
});
