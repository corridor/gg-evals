import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { FirstScreen } from '../src/renderer/first/FirstScreen';
import {
  firstRun,
  gradedAs,
  likelyAgents,
  type Moment,
  momentOf,
  runScreen,
} from '../src/renderer/first/moments';
import type { FirstProps } from '../src/renderer/first/use-first';
import { evalNeed } from '../src/renderer/needs';
import { AddHelpContext, type AddHelpState, type Looked } from '../src/renderer/proposal';
import { NEW_DRAFT } from '../src/renderer/recent';
import type { Adding } from '../src/renderer/saving';
import type {
  CatalogEntry,
  FindResult,
  FoundAgent,
  Outcome,
  Proposal,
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

const broken = { ok: false as const, reason: 'engine' as const, error: 'It broke.' };
const bot = agent('bot');
const maybe = agent('maybe', { sure: false });

describe('which screen it is', () => {
  const none = {
    repo: '/x',
    results: ok([]),
    listed: 0,
    ranHere: false,
    chosen: null,
    every: false,
    up: false,
  };
  const runs = ok([{}] as RunResult[]);

  it('is the first only for someone who has yet to run anything', () => {
    expect(runScreen({ ...none, repo: null, results: null })).toBe('first');
    expect(runScreen(none)).toBe('first');
    expect(runScreen({ ...none, listed: 1 })).toBe('first');
    expect(runScreen({ ...none, listed: 1, results: runs })).toBe('every');
    expect(runScreen({ ...none, listed: 1, ranHere: true })).toBe('every');
    expect(runScreen({ ...none, listed: 1, every: true })).toBe('every');
  });

  it('stays the first under someone who is on it when a run starts, ends or is read, until they want more', () => {
    const up = { ...none, listed: 1, up: true };
    for (const more of [{ ranHere: true }, { results: runs }, { results: broken, ranHere: true }]) {
      expect(runScreen({ ...up, ...more })).toBe('first');
      expect(runScreen({ ...up, ...more, up: false })).toBe('every');
      expect(runScreen({ ...up, ...more, every: true })).toBe('every');
    }
  });

  it("isn't decided before the runs are read, as another would take its place", () => {
    for (const listed of [0, 1]) expect(runScreen({ ...none, listed, results: null })).toBe('wait');
  });

  it('is the one with every choice for an eval that takes them, once there is an agent', () => {
    const customer = entry('customer', { publishedUserModel: 'x/y' });
    const attack = entry('attack', { couldLookAdversarial: 'It attacks.' });
    const web = entry('web', { needs: ['web'] });
    expect(runScreen({ ...none, listed: 1, chosen: web })).toBe('first');
    expect(runScreen({ ...none, listed: 1, chosen: customer })).toBe('every');
    expect(runScreen({ ...none, listed: 1, chosen: attack })).toBe('every');
    expect(runScreen({ ...none, listed: 0, chosen: customer })).toBe('first');
  });
});

describe('where the person is', () => {
  const at = (more: Partial<Parameters<typeof momentOf>[0]>) =>
    momentOf({
      ...{ starting: false, repo: '/x', found: foundWith({}), finding: null },
      ...{ looked: { at: 'idle' }, chosen: null, agent: null, choosing: false, several: false },
      ...more,
    });
  const found = foundWith({ found: [bot] });
  const listed = foundWith({ listed: [bot] });
  const proposal = { agents: [bot] } as Proposal;

  it('goes from the folder to the agent, and from there to the run', () => {
    expect(at({ repo: null, found: null })).toBe('folder');
    expect(at({ found: null, finding: 'open' })).toBe('reading');
    expect(at({})).toBe('none');
    expect(at({ found })).toBe('unsure');
    expect(at({ found, looked: { at: 'looking' } })).toBe('helped');
    expect(at({ found, looked: { at: 'done', outcome: ok(proposal) } })).toBe('helped');
    expect(at({ found, agent: bot })).toBe('found');
    expect(at({ found: listed, agent: bot })).toBe('ready');
    expect(at({ found: listed, agent: bot, choosing: true })).toBe('found');
    // Which of several it is, is for the person to say.
    expect(at({ found: listed, several: true })).toBe('found');
  });

  it('is ready only once the folder was read again with the chosen agent saved in it', () => {
    const chosen = { chosen: 'bot', agent: bot };
    expect(at({ ...chosen, found })).toBe('found');
    expect(at({ ...chosen, found, finding: 'saved' })).toBe('saved');
    expect(at({ ...chosen, found: broken })).toBe('unlisted');
    expect(at({ ...chosen, found: broken, finding: 'again' })).toBe('saved');
    expect(at({ ...chosen, found: listed })).toBe('ready');
    // One from Claude Code isn't among those found, and another that is saved doesn't stand in for it.
    const other = { found: foundWith({ listed: [agent('other')] }), agent: agent('other') };
    expect(at({ ...other, chosen: 'bot', finding: 'saved' })).toBe('saved');
  });

  it('is ready with a saved agent chosen while another is being saved', () => {
    const outcome = ok({ agents: [agent('other')] } as Proposal);
    expect(
      at({ found: listed, chosen: 'bot', agent: bot, looked: { at: 'saving', outcome } }),
    ).toBe('ready');
  });

  it('has the agents to choose from after a look that failed or found nothing', () => {
    for (const outcome of [broken, ok({ agents: [] as FoundAgent[] } as Proposal)]) {
      const looked = { at: 'done' as const, outcome };
      expect(at({ found, looked })).toBe('unsure');
      expect(at({ found, looked, chosen: 'bot', agent: bot, choosing: true })).toBe('found');
    }
  });
});

it('is about a saved agent before one that was found, and never one that may not be theirs', () => {
  const saved = agent('saved', { sure: undefined });
  expect(likelyAgents(result({ listed: [saved], found: [maybe, bot] }))).toEqual([saved, bot]);
});

it('waits for a model to grade it', () => {
  expect(firstRun(bot, entry('q'), status(true)).blocked).toBe(false);
  expect(firstRun(bot, entry('q'), status(false)).blocked).toBe(true);
  expect(firstRun(bot, entry('q'), null).blocked).toBe(true);
});

it('keeps the grader that it found on the way to choosing a model for the agent', () => {
  const ollama = {
    name: 'Ollama',
    address: '127.0.0.1:11434',
    models: ['ollama/llama3'],
    problem: null,
  };
  const run = firstRun(bot, entry('q'), { ...status(false), local: [ollama] });
  expect(run.grader).toBe('ollama/llama3');
  const before = { ...NEW_DRAFT, graders: { other: 'x/y' } };
  expect(gradedAs(run, before)).toEqual({ graders: { other: 'x/y', q: 'ollama/llama3' } });
  // The engine's own choice stays the engine's.
  expect(gradedAs(firstRun(bot, entry('q'), status(true)), before)).toEqual({});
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
      ...{ onEveryChoice: nothing, adding: null, ...more },
    };
    const state: AddHelpState = {
      ...{ status: ok(status(true)), looked, saveError: null, onLook: nothing },
      ...{ onCancel: nothing, onDismiss: nothing, onSave: nothing, onAdded: nothing },
    };
    const page = createElement(FirstScreen, props);
    return renderToStaticMarkup(createElement(AddHelpContext, { value: state }, page));
  };
  /** The main buttons that are in view. */
  const main = (html: string) =>
    html.replace(/<details.*?<\/details>/g, '').match(/<button[^>]*class="go[ "][^>]*>/g) ?? [];

  const help = { prompt: 'Find it', example: 'agents: []' };
  const saved = { found: foundWith({ listed: [bot] }) };
  const picked = { choice: { agent: null, evalId: 'q' } };
  const ready = { ...saved, ...picked };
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
      ['helped', { found: foundWith({ help }) }, proposed],
      ['ready', saved],
      ['ready', ready],
    ];
    for (const [moment, props, looked] of moments) {
      const buttons = main(screen(props, looked));
      expect(buttons, moment).toHaveLength(1);
      expect(buttons[0], moment).not.toContain('disabled');
    }
  });

  it('chooses none of several agents, saved or not, and goes on once the person has', () => {
    const two = [bot, agent('other')];
    for (const some of [{ found: two }, { listed: two }]) {
      const ticked = (html: string) =>
        (html.match(/<input type="radio"[^>]*name="first-agent"[^>]*>/g) ?? []).map((r) =>
          r.includes('checked'),
        );
      const html = screen({ found: foundWith(some) });
      expect(ticked(html)).toEqual([false, false]);
      expect(main(html)).toHaveLength(1);
      expect(main(html)[0]).toContain('disabled');
    }
    const other = screen({
      ...{ found: foundWith({ listed: two }), choice: { agent: 'other', evalId: null } },
    });
    expect(other).toContain('other is saved. Next, choose an eval');
    // With one saved there is nothing to choose, whatever else was found.
    const one = screen({ found: foundWith({ listed: [bot], found: [agent('other')] }) });
    expect(one).toContain('bot is saved. Next, choose an eval');
  });

  it('chooses no eval for the person', () => {
    const html = screen(saved);
    expect(html).not.toContain('Eval q');
    expect(html).toMatch(/class="go"[^>]*>Choose an eval</);
    expect(html).not.toMatch(/>Start</);
    expect(screen(ready)).toContain('Eval q');
  });

  it('shows the code that Claude Code wrote before it is saved', () => {
    expect(screen({ found: foundWith({ help }) }, proposed)).toContain('def answer(question)');
  });

  it('says in the words of the full screen what the grader needs when no model is connected', () => {
    const need = evalNeed(entry('q'), status(false));
    expect(need?.missing).toBe(true);
    const html = screen({ ...ready, status: ok(status(false)) });
    expect(html).toContain(need?.say);
    expect(main(html)[0]).toContain('disabled');
    expect(screen(ready)).not.toContain(need?.say);
  });

  it('says what runs, who pays and which key is missing before the run starts', () => {
    expect(screen(ready)).toContain('own code</strong>');
    expect(screen(ready)).toContain('on your Claude plan');
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY', model: null };
    const without = screen({
      ...{ ...picked, found: foundWith({ listed: [agent('bot', { missingKey })] }) },
    });
    expect(without).toContain('OPENAI_API_KEY');
    expect(without).toContain('will most likely fail');
    expect(without).toMatch(/>Run anyway</);
    expect(without).not.toMatch(/>Start</);
    // It may get the key in a way that gg-eval doesn't see.
    expect(main(without)[0]).not.toContain('disabled');
  });

  it('offers another model where a key is missing, for an agent that can be put on one', () => {
    const missingKey = { provider: 'OpenAI', variable: 'OPENAI_API_KEY', model: null };
    const row = (more: Partial<FoundAgent>) =>
      screen({ ...picked, found: foundWith({ listed: [agent('bot', more)] }) });
    expect(row({ missingKey })).toContain('Choose another model');
    expect(row({})).not.toContain('Choose another model');
    const address = { type: 'http', runs: 'https://agent.example.com/v1/chat/completions' };
    const unset = row({
      missingKey: { provider: null, variable: 'BOT_KEY', model: null },
      ...address,
    });
    expect(unset).toContain('can&#x27;t run without BOT_KEY');
    expect(unset).not.toContain('Choose another model');
    expect(main(unset)[0]).toContain('disabled');
  });

  it('asks which agent it is once, and says plainly that gg-eval is not sure', () => {
    const html = screen({ found: foundWith({ found: [maybe], help }) });
    expect(html).toContain('isn&#x27;t sure which agent is yours.</p>');
    expect(html.match(/<h2[^>]*>[^<]*which[^<]*agent/gi)).toHaveLength(1);
  });

  it('takes a command or a web address wherever the agent that is meant was not found', () => {
    for (const [found, choice] of [
      [{ help }, null],
      [{ found: [maybe], help }, null],
      [{ found: [bot], help }, null],
      [{ found: [bot, maybe], help }, 'maybe'],
    ] as const) {
      const html = screen({
        found: foundWith({ ...found, found: 'found' in found ? [...found.found] : [] }),
        choice: { agent: choice, evalId: null },
      });
      expect(html.match(/Use a command or web address/g)).toHaveLength(1);
      expect(html).toContain('Write it by hand');
    }
  });

  it('says which command starts, or where the questions go, before the run', () => {
    const row = (more: Partial<FoundAgent>) =>
      screen({
        found: foundWith({
          listed: [agent('bot', { about: `Starts ${more.runs ?? ''}`, ...more })],
        }),
        ...picked,
      });
    const command = row({ type: 'command', runs: 'node bot.js --fast' });
    expect(command).toContain('Starts <code>node bot.js --fast</code>');
    expect(command.match(/node bot\.js/g)).toHaveLength(1);
    const address = row({ type: 'http', runs: 'https://agent.example.com/v1/chat/completions' });
    expect(address).toContain('goes to <code>https://agent.example.com/v1/chat/completions</code>');
    for (const html of [command, address]) expect(html).not.toContain('own code</strong>');
  });

  it('asks which agent it is, and not whether it is one that was found, after one was typed', () => {
    const second = (more: Partial<FirstProps>) =>
      screen(more)
        .match(/<h2[^>]*>[^<]*/g)?.[1]
        ?.replace(/.*>/, '');
    const found = second(ready);
    const typed = second({ found: foundWith({ help }) });
    expect(typed).not.toBe(found);
    for (const type of ['command', 'http'])
      expect(second({ found: foundWith({ listed: [agent('bot', { type })] }) })).toBe(typed);
    // Before the folder is read again with it.
    const saved = (more: Partial<Adding>) =>
      second({
        ...{ choice: { agent: 'bot', evalId: null }, finding: 'saved' },
        adding: { names: ['bot'], outcome: ok(null), ...more },
      });
    expect(saved({ typed: true })).toBe(typed);
    expect(saved({})).toBe(found);
  });

  it("can't start while another run is going, or with nothing to grade it", () => {
    expect(main(screen({ ...ready, running: true }))[0]).toContain('disabled');
    expect(main(screen({ ...ready, status: ok(status(false)) }))[0]).toContain('disabled');
  });

  it('keeps the eval that was chosen, from the folder to the run', () => {
    const chosen = {
      catalog: ok([entry('q'), entry('web', { needs: ['web'] })]),
      choice: { agent: null, evalId: 'web' },
    };
    for (const more of [{ repo: null, found: null }, { found: foundWith({ found: [bot] }) }, saved])
      expect(screen({ ...chosen, ...more })).toContain('Eval web');
    expect(screen({ ...chosen, ...saved })).not.toContain('Eval q');
  });

  const chosen = { choice: { agent: 'bot', evalId: null } };

  it("can't start before the saved agent is read, and offers to read it again when that fails", () => {
    const wait = screen({ ...chosen, found: foundWith({ found: [bot] }), finding: 'saved' });
    expect(main(wait)).toHaveLength(0);
    const lost = screen({ ...chosen, found: broken });
    expect(lost).toContain('It broke.');
    expect(main(lost)).toHaveLength(1);
  });

  it('saves an agent once at a time, and again if it failed or it was not kept', () => {
    const save = (outcome: Outcome<null> | null) =>
      screen({
        ...{ ...chosen, found: foundWith({ found: [bot] }) },
        adding: { names: ['bot'], outcome },
      });
    expect(main(save(null))[0]).toContain('disabled');
    expect(save(broken)).toContain('It broke.');
    expect(main(save(broken))[0]).not.toContain('disabled');
    expect(save(ok(null))).toMatch(/bot isn(&#x27;|')t in gg-eval.yaml any more/);
    expect(main(save(ok(null)))[0]).not.toContain('disabled');
  });

  it('has a way to a grader when none of the connected models is one by itself', () => {
    const key = { provider: 'openrouter', set: true, problem: null, models: [] };
    const some = { ...status(false), keys: [key] } as unknown as Status;
    const html = screen({ ...ready, status: ok(some) });
    expect(main(html)).toHaveLength(1);
    expect(main(html)[0]).not.toContain('disabled');
    expect(html).not.toContain('Connect a model');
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
