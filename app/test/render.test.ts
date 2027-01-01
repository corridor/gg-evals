import { createElement, isValidElement, type ReactNode, useState } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { sharedRun } from '../src/main/share';
import type { Draft } from '../src/renderer/Composer';
import { advance, STARTING } from '../src/renderer/progress';
import type { ResultsPlace } from '../src/renderer/ResultsView';
import type { RecentRun, SessionRun } from '../src/renderer/recent';
import { countsOf, nextTiles } from '../src/renderer/task-tiles';
import { NOT_TIMED } from '../src/renderer/time-left';
import {
  type CatalogEntry,
  RUN_HOW,
  type RunProgress,
  type RunResult,
  type Status,
  type TaskStep,
  type TaskTranscript,
} from '../src/shared/api';

// A date is shown without its year only in that year.
vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-31T12:00:00Z') });

// The page's modules reach for the preload's API when they load.
let HowDialog: typeof import('../src/renderer/HowItWorks').HowDialog;
let RunDetails: typeof import('../src/renderer/RunDetails').RunDetails;
let RunCard: typeof import('../src/renderer/RunCard').RunCard;
let Sidebar: typeof import('../src/renderer/Sidebar').Sidebar;
let CompareView: typeof import('../src/renderer/CompareView').CompareView;
let AgentsView: typeof import('../src/renderer/AgentsView').AgentsView;
let ResultsView: typeof import('../src/renderer/ResultsView').ResultsView;
let ConnectModel: typeof import('../src/renderer/ConnectModel').ConnectModel;
let CliSteps: typeof import('../src/renderer/SetupGuide').CliSteps;
let Composer: typeof import('../src/renderer/Composer').Composer;
let menuStart: typeof import('../src/renderer/use-start').menuStart;
let checkedKey: typeof import('../src/renderer/Composer').checkedKey;
let Transcript: typeof import('../src/renderer/RunTasks').Transcript;
let Asks: typeof import('../src/renderer/RunTasks').Asks;
let EvalDetail: typeof import('../src/renderer/EvalsView').EvalDetail;
let HowButton: typeof import('../src/renderer/HowItWorks').HowButton;
let TaskBody: typeof import('../src/renderer/RunTasks').TaskBody;
let ShareDialog: typeof import('../src/renderer/ShareDialog').ShareDialog;
let shareControls: typeof import('../src/renderer/ShareDialog').shareControls;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ HowButton, HowDialog } = await import('../src/renderer/HowItWorks'));
  ({ RunDetails } = await import('../src/renderer/RunDetails'));
  ({ RunCard } = await import('../src/renderer/RunCard'));
  ({ Sidebar } = await import('../src/renderer/Sidebar'));
  ({ CompareView } = await import('../src/renderer/CompareView'));
  ({ ConnectModel } = await import('../src/renderer/ConnectModel'));
  ({ CliSteps } = await import('../src/renderer/SetupGuide'));
  ({ Composer, checkedKey } = await import('../src/renderer/Composer'));
  ({ menuStart } = await import('../src/renderer/use-start'));
  ({ AgentsView } = await import('../src/renderer/AgentsView'));
  ({ ResultsView } = await import('../src/renderer/ResultsView'));
  ({ EvalDetail } = await import('../src/renderer/EvalsView'));
  ({ Asks, Transcript, TaskBody } = await import('../src/renderer/RunTasks'));
  ({ ShareDialog, shareControls } = await import('../src/renderer/ShareDialog'));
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
  tasks: null,
  evalTasks: 114,
  agentType: null,
  agentModel: null,
  evalVersion: null,
  ggEvalVersion: null,
  agentOn: null,
  runOn: null,
  paidBy: { agent: null, grader: null, customer: null },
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
  couldLookAdversarial: null,
};

const text = (html: string) =>
  html
    // Where a name can break, it is still one name.
    .replace(/(<\/span>)?<wbr\/>(<span class="whole">)?/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, ' ');

describe('RunDetails', () => {
  it('shows a run with no grader and a customer without printing null', () => {
    const html = renderToStaticMarkup(createElement(RunDetails, { result: tau2, entry }));
    const shown = text(html);
    expect(shown).not.toMatch(/\bnull\b|undefined|NaN/);
    expect(shown).toContain('Checked by the eval itself');
    expect(shown).toContain('Customer model anthropic/claude-haiku-5-5');
    expect(shown).toContain('Published scores Their customer openai/gpt-4.1-2025-04-14');
    expect(shown).toContain('customer 209,365');
    expect(shown).toContain('for the customer');
    expect(shown).not.toContain('Grader');
  });

  it('lists published scores best first, with the caption and the note once', () => {
    const shown = text(renderToStaticMarkup(createElement(RunDetails, { result: tau2, entry })));
    expect(shown.indexOf('Claude-Sonnet-4.5')).toBeLessThan(shown.indexOf('GPT-5 '));
    expect(shown.match(/Each from its own setup/g)).toHaveLength(1);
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

const NO_KEY = {
  reason: "Your agent stopped with an error: OPENAI_API_KEY isn't set.",
  help: 'The problem is in your agent. Set OPENAI_API_KEY.',
};
const KEYLESS = "Traceback (most recent call last): KeyError: 'OPENAI_API_KEY'";

/** What opens "How an eval works" in what is drawn, if anything does. */
const howOpener = (node: ReactNode): (() => void) | undefined => {
  if (Array.isArray(node)) return node.map(howOpener).find((found) => found !== undefined);
  if (!isValidElement<{ children?: ReactNode; onOpen?: () => void }>(node)) return undefined;
  return node.type === HowButton ? node.props.onOpen : howOpener(node.props.children);
};

/** A run's card with the words pressed while its tasks load, which React renders again with the state it sets. */
function HowPressed({ loading, loaded }: { loading: SessionRun; loaded: SessionRun }) {
  const [run, setRun] = useState(loading);
  const shown = RunCard({
    run,
    result: null,
    entry,
    openRepo: '/repo',
    onAgain: null,
    onMore: () => {},
    onOther: () => {},
  });
  if (run === loading) {
    howOpener(shown)?.();
    setRun(loaded);
  }
  return shown;
}

describe('RunCard', () => {
  const card = (run: SessionRun | null, result: RunResult | null, of = entry) =>
    renderToStaticMarkup(
      createElement(RunCard, {
        run,
        result,
        entry: of,
        openRepo: '/repo',
        onAgain: () => {},
        onMore: () => {},
        onOther: () => {},
      }),
    );
  const going = (...events: RunProgress[]): SessionRun => {
    const run: SessionRun = {
      id: 1,
      evalId: 'tau2_retail',
      agent: 'support',
      agentModel: null,
      tasks: 8,
      userModel: null,
      grader: null,
      how: RUN_HOW,
      repo: '/repo',
      startedAt: Date.now(),
      finishedAt: null,
      outcome: null,
      progress: STARTING,
      tiles: [],
      timing: NOT_TIMED,
      expected: null,
    };
    for (const event of events) {
      run.progress = advance(run.progress, event);
      run.tiles = nextTiles(run.tiles, countsOf(run.progress));
    }
    return run;
  };
  const tiles = (html: string, kind: string) =>
    (html.match(/class="tiles.*?<\/div>/s)?.[0] ?? '').split(`tile-${kind}`).length - 1;
  const task = (correct: number, errors: number): RunProgress => ({
    event: 'task',
    done: 3,
    tasks: 8,
    correct,
    incorrect: 0,
    notAttempted: null,
    errors,
  });

  it('holds a place for every task before the first ends, and says no range while it runs', () => {
    const html = card(going(), null);
    expect(tiles(html, 'waiting')).toBe(8);
    expect(text(html)).toContain('0 of 8 done');
    expect(text(html)).not.toContain('likely');
    expect(text(html)).toContain('Cancel');
  });

  it('turns a failed tile correct when its task is run again', () => {
    const before = card(going(task(2, 1)), null);
    expect([tiles(before, 'correct'), tiles(before, 'failed')]).toEqual([2, 1]);
    const after = card(going(task(2, 1), task(3, 0)), null);
    expect([tiles(after, 'correct'), tiles(after, 'failed')]).toEqual([3, 0]);
  });

  it('shows a saved run with its score, its place and what to do next', () => {
    const html = card(null, tau2);
    const shown = text(html);
    expect(shown).toContain('3 of 5 correct');
    expect(shown).toContain(
      'The blue bar is the margin of error: on all 114 tasks it would likely score 23% to 88%. More tasks narrow it.',
    );
    expect(shown).toContain('2 of 2 published scores are inside it');
    expect(shown).toContain('support your run 3 of 5 correct');
    // Best first, with the run in its place.
    const names = [
      ...html.matchAll(/class="field-name">(.*?)<\/span>(?=<span class="field-setup)/g),
    ];
    expect(names.map((n) => text(n[1] ?? '').trim())).toEqual([
      'Claude-Sonnet-4.5',
      'GPT-5',
      'support',
    ]);
    expect(shown).toContain('Run 20 tasks');
    expect([tiles(html, 'correct'), tiles(html, 'wrong')]).toEqual([3, 2]);
  });

  it('names the model the agent used, or says that it is not known', () => {
    const models = ['gpt-4.1', 'gpt-4.1-mini'];
    const shown = text(card(null, { ...tau2, agentModels: models }));
    expect(shown).toContain('support on gpt-4.1 and gpt-4.1-mini');
    expect(shown).toContain('support (gpt-4.1 and gpt-4.1-mini) your run 3 of 5 correct');
    expect(shown).toContain('Agent model gpt-4.1, gpt-4.1-mini');
    expect(text(card(null, tau2))).toContain('support , model not known 3 of 5 correct');
    expect(text(card(null, { ...tau2, agentModel: 'claude-sonnet-5-5' }))).toContain(
      'support on claude-sonnet-5-5',
    );
    // What Claude Code said when a run was on two.
    const note =
      'The agent ran on more than one model: claude-sonnet-5-6 (2), claude-sonnet-5-7 (1).';
    expect(text(card(null, { ...tau2, agentModel: 'claude-sonnet-5-6', note }))).toContain(note);
    // While it runs, once the agent has said it.
    expect(text(card(going(), null))).toContain('support , model not known yet');
    const said = going({ ...task(2, 1), agentModels: ['gpt-4.1'] } as RunProgress);
    expect(text(card(said, null))).toContain('support on gpt-4.1');
  });

  it('says that the published scores had another grader only when it was another', () => {
    const publishedGrader = 'openai/gpt-4.1-2025-04-14';
    const graded = (grader: string) =>
      text(card(null, { ...tau2, publishedUserModel: null, grader, publishedGrader }));
    expect(graded('openai/o3')).toContain(publishedGrader);
    expect(graded('openai/gpt-4.1')).not.toContain(publishedGrader);
  });

  it('looks the same just finished as it does later, read from its log', () => {
    const result: RunResult = {
      ...tau2,
      seconds: 113,
      tasks: ['correct', 'incorrect', 'correct', 'correct', 'incorrect'].map((outcome, i) => ({
        id: String(i),
        outcome: outcome as 'correct' | 'incorrect',
        epoch: null,
      })),
    };
    const run = going(task(2, 1));
    run.outcome = { ok: true, value: result };
    // It took longer here than the run did: the engine had to start.
    run.finishedAt = run.startedAt + 200_000;
    const aside = (html: string) => html.replace(/<p class="visually-hidden".*?<\/p>/s, '');
    expect(aside(card(run, result))).toBe(aside(card(null, result)));
    expect(card(null, result)).toContain('<span class="nowrap">took 1\u00a0min\u00a053\u00a0s');
  });

  it('keeps "How an eval works" open when the tasks it was opened over have loaded', () => {
    const html = renderToStaticMarkup(
      createElement(HowPressed, { loading: going(), loaded: going({ event: 'start', tasks: 8 }) }),
    );
    expect(text(html)).not.toContain('Loading the tasks');
    expect(html).toContain('id="how-title"');
  });

  it('says the time left, and that it is not known before it can be', () => {
    expect(text(card(going(), null))).toContain('estimating time left');
    const run = { ...going(), expected: 300 };
    expect(text(card(run, null))).toContain('about 5 min left');
  });

  it('says there is no score, and why, when every task failed', () => {
    const failed: RunResult = {
      ...tau2,
      scores: [
        { name: 'correct', count: 0 },
        { name: 'incorrect', count: 0 },
      ],
      graded: 0,
      likely: null,
      errors: [KEYLESS, KEYLESS],
      failures: [{ ...NO_KEY, tasks: 2, error: KEYLESS }],
      notRun: 0,
    };
    const html = card(null, failed);
    const shown = text(html);
    expect(shown).toContain('No score all 2 tasks failed');
    expect(shown).toContain('All 2 tasks failed.');
    expect(shown).toContain(`${NO_KEY.reason} ${NO_KEY.help} Full error Traceback`);
    expect(shown.split(NO_KEY.reason)).toHaveLength(2);
    // The whole error is there to open.
    expect(html).toMatch(/<details><summary>Full error<\/summary><pre class="plain">Traceback/);
    expect(shown).not.toContain('0 of 0');
    const early = text(card(null, { ...failed, notRun: 6 }));
    expect(early).toContain(
      "The first 2 tasks all failed the same way, so gg-eval didn't start the other 6.",
    );
  });

  it('says what each different failure was, and how many tasks failed so', () => {
    const odd = { reason: 'The model is overloaded', help: null, tasks: 1, error: 'Overloaded' };
    const failures = [{ ...NO_KEY, tasks: 2, error: KEYLESS }, odd];
    const errors = [KEYLESS, KEYLESS, 'Overloaded', 'other'];
    const shown = text(card(null, { ...tau2, errors, failures }));
    expect(shown).toContain(`${NO_KEY.reason} 2 tasks.`);
    expect(shown).toContain('The model is overloaded. 1 task.');
    expect(shown).toContain('1 task failed in other ways.');
  });

  it('shows what only makes sense beside a score when there is one, and not without', () => {
    const graded: RunResult = {
      ...tau2,
      grader: 'claude-code/claude-sonnet-5-5',
      publishedGrader: 'openai/gpt-4.1-2025-04-14',
      note: 'Compare with care.',
      errors: [KEYLESS],
      tasks: [{ id: '1', epoch: null, outcome: 'error' }],
    };
    const only = [
      'Each from its own setup.',
      'Published scores were graded by',
      'Published scores Their grader',
      'Their customer',
      'Open one to see its answer and grade.',
      'Claude-Sonnet-4.5',
      'Compare with care.',
      'How this differs',
    ];
    const differing = { ...entry, differs: 'One trial of each task.' };
    const shows = (result: RunResult) => {
      const shown = text(card(null, result, differing));
      return only.filter((said) => shown.includes(said));
    };
    expect(shows(graded)).toEqual(only);
    expect(shows({ ...graded, graded: 0, likely: null })).toEqual([]);

    const more = /Run \d+ tasks/;
    expect(text(card(null, graded))).toMatch(more);
    expect(text(card(null, { ...graded, graded: 0, likely: null }))).not.toMatch(more);
  });

  it('says how far a stopped run got, and gives no score', () => {
    const run = going(task(2, 1));
    run.outcome = { ok: false, reason: 'cancelled', error: 'Stopped.' };
    const shown = text(card(run, null));
    expect(shown).toContain('3 of 8 done when it stopped');
    expect(shown).not.toMatch(/likely|Cancel/);
    expect(shown).toContain('Run again');
  });
});

describe('CompareView', () => {
  const compare = (a: RunResult, b: RunResult) =>
    text(
      renderToStaticMarkup(
        createElement(CompareView, {
          a,
          b,
          runs: [a, b],
          entry,
          onPick: () => {},
          onBack: () => {},
          backLabel: 'Every run',
          onOpenRun: () => {},
          repo: '/repo',
        }),
      ),
    );

  it('says what the two bars are, with their numbers, and which model each run used', () => {
    const b = { ...tau2, agent: 'billing', agentModels: ['gpt-4.1'], log: '/repo/y.eval' };
    const shown = compare(tau2, b);
    expect(shown).toContain(
      'On all 114 tasks, support would likely score 23% to 88% and billing 23% to 88%.',
    );
    expect(shown).toContain('Agent model not known gpt-4.1');
  });

  it('names two agents and says when their ranges overlap', () => {
    const shown = compare(tau2, { ...tau2, agent: 'billing', log: '/repo/.gg-eval/logs/y.eval' });
    expect(shown).toContain('support against billing on τ²-bench retail');
    expect(shown).toContain('The ranges overlap, so support and billing are too close to call.');
    expect(shown).toMatch(/Tasks graded 5 5/);
  });

  it("says when one agent's two runs were on different models", () => {
    const [a, b] = [
      { ...tau2, agentModel: 'claude-sonnet-5-5' },
      { ...tau2, agentModel: 'claude-sonnet-5-6', log: '/repo/.gg-eval/logs/y.eval' },
    ];
    expect(compare(a, b)).toContain(
      'The agent ran on claude-sonnet-5-5 in one and claude-sonnet-5-6 in the other.',
    );
    expect(compare(a, { ...b, agent: 'billing' })).not.toContain('The agent ran on');
    expect(compare(a, { ...b, agentModel: null })).not.toContain('The agent ran on');
    expect(compare(a, { ...b, agentModel: 'claude-sonnet-5-5-20260901' })).not.toContain(
      'The agent ran on',
    );
    const called = (r: RunResult, agentModels: string[]) => ({
      ...r,
      agentModel: null,
      agentModels,
    });
    expect(compare(called(a, ['gpt-4.1']), called(b, ['gpt-4.1', 'o3']))).toContain(
      'The agent ran on gpt-4.1 in one and gpt-4.1, o3 in the other.',
    );
    const played = (userModel: string) => compare({ ...a, userModel }, { ...a, userModel: 'x/m' });
    expect(played('x/m-20260901')).not.toContain('Different models played the customer');
    expect(played('x/n')).toContain('Different models played the customer');
  });

  it('names two runs of one agent by their dates', () => {
    const older: RunResult = {
      ...tau2,
      when: '2026-12-10T10:00:00+00:00',
      scores: [
        { name: 'correct', count: 0 },
        { name: 'incorrect', count: 40 },
      ],
      graded: 40,
      likely: [0, 0.09],
      log: '/repo/.gg-eval/logs/z.eval',
    };
    const shown = compare(tau2, older);
    expect(shown).toContain('support on τ²-bench retail');
    expect(shown).toContain(
      'the difference is likely real: the Dec 20 run did better than the Dec 10 run.',
    );
  });
});

describe('AgentsView', () => {
  it('puts the agents found but not saved first, with one action to save them all', () => {
    const shown = text(
      renderToStaticMarkup(
        createElement(AgentsView, {
          repo: '/repo',
          found: {
            ok: true,
            value: {
              listed: [{ name: 'support', type: 'python', about: null, model: null }],
              found: [
                {
                  name: 'research',
                  type: 'langgraph',
                  about: 'LangGraph, research in langgraph.json',
                  model: null,
                },
                { name: 'claude-code', type: 'claude-code', about: null, model: null },
              ],
              outOfReach: [],
              problems: [],
              skipped: [],
              help: null,
            },
          },
          finding: null,
          results: [tau2],
          resultsFailed: null,
          catalog: [entry],
          open: null,
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
          onRemove: () => Promise.resolve(null),
          onSuggest: () => {},
          onRun: () => {},
          onChoose: () => {},
          onOpenPair: () => {},
        }),
      ),
    );
    expect(shown).toContain('1 saved, 2 more found: 1 in your code and Claude Code');
    // Claude Code isn't an agent in the code, so it has only its own Save.
    expect(shown).toContain('Save research');
    expect(shown.indexOf('research')).toBeLessThan(shown.indexOf('support'));
    expect(shown).toContain('LangGraph, research in langgraph.json');
    expect(shown).toMatch(/τ²-bench retail .*60%/);
  });

  it('says how many folders it could not read', () => {
    const shown = text(
      renderToStaticMarkup(
        createElement(AgentsView, {
          repo: '/repo',
          found: {
            ok: true,
            value: {
              listed: [],
              found: [],
              outOfReach: [],
              problems: [],
              skipped: ['icloud', 'b'],
              help: null,
            },
          },
          finding: null,
          results: [],
          resultsFailed: null,
          catalog: [],
          open: null,
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
          onRemove: () => Promise.resolve(null),
          onSuggest: () => {},
          onRun: () => {},
          onChoose: () => {},
          onOpenPair: () => {},
        }),
      ),
    );
    expect(shown).toMatch(/Skipped 2 folders or files it couldn't read, e.g. icloud/);
  });
});

describe('Sidebar', () => {
  it('can reach every run, past the newest twelve', () => {
    const runs: RecentRun[] = Array.from({ length: 13 }, (_, i) => ({
      key: `run-${String(i)}`,
      open: { id: i },
      evalId: `eval-${String(i)}`,
      agent: 'support',
      when: Date.parse('2026-12-20T10:00:00Z') - i * 60_000,
      state: 'failed',
      result: null,
      run: null,
    }));
    const shown = text(
      renderToStaticMarkup(
        createElement(Sidebar, {
          section: 'run',
          onSection: () => {},
          repo: '/repo',
          recent: ['/repo'],
          onPick: () => {},
          onChoose: () => {},
          onForget: () => {},
          onClose: () => {},
          agentCount: 1,
          runs,
          shown: null,
          onOpenRun: () => {},
          titleOf: (id) => id,
          partnerOf: () => null,
          onCompare: () => {},
          status: null,
          checking: false,
          onCheck: () => {},
          onPoll: () => Promise.resolve(),
          onConnected: () => Promise.resolve(),
        }),
      ),
    );
    expect(shown).toContain('eval-11');
    expect(shown).not.toContain('eval-12');
    expect(shown).toContain('Show 1 more');
  });
});

describe('findings from the review of the screens for results', () => {
  const pair: ResultsPlace = { at: 'pair', agent: 'support', evalId: 'tau2_retail' };
  const pairPage = (value: RunResult[], place: ResultsPlace = pair) =>
    renderToStaticMarkup(
      createElement(ResultsView, {
        repo: '/repo',
        results: { ok: true, value },
        agents: ['support'],
        catalog: [entry],
        place,
        onPlace: () => {},
        onReload: () => {},
        onChoose: () => {},
        onSection: () => {},
        onCompose: () => {},
        onOpenRun: () => {},
        runCard: (result) => `the card of ${result.log}`,
      }),
    );

  it('names the model of each run in the list, with its range in numbers', () => {
    const rows = (r: RunResult) => text(pairPage([r], { at: 'list' }));
    expect(rows({ ...tau2, agentModels: ['gpt-4.1'] })).toContain('support gpt-4.1 Dec 20');
    expect(rows(tau2)).toContain('support model not known Dec 20');
    expect(rows(tau2)).toContain('3 of 5 correct, likely 23% to 88%');
  });

  it('opens an agent on an eval as the card of its newest run', () => {
    expect(pairPage([tau2])).toContain(`the card of ${tau2.log}`);
    expect(pairPage([tau2])).not.toContain('Every run');
    const older = { ...tau2, when: '2026-12-18T10:00:00+00:00', log: '/repo/older.eval' };
    const two = text(pairPage([older, tau2]));
    expect(two).toContain(`the card of ${tau2.log} Every run`);
    expect(two).toContain('Choose two runs to compare');
  });

  it('draws the overlap in each lane, where the ranges are', () => {
    const html = renderToStaticMarkup(
      createElement(CompareView, {
        a: tau2,
        b: { ...tau2, agent: 'billing', log: '/repo/.gg-eval/logs/y.eval' },
        runs: [tau2],
        entry,
        onPick: () => {},
        onBack: () => {},
        backLabel: 'Every run',
        onOpenRun: () => {},
        repo: '/repo',
      }),
    );
    expect(html.match(/<span class="lane-plot"><span class="lane-overlap"/g)?.length).toBe(2);
  });

  it("says an agent's runs couldn't be read, not that it has none", () => {
    const shown = text(
      renderToStaticMarkup(
        createElement(AgentsView, {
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
          results: [],
          resultsFailed: { ok: false, reason: 'engine', error: 'The logs could not be read.' },
          catalog: [entry],
          open: 'support',
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
          onRemove: () => Promise.resolve(null),
          onSuggest: () => {},
          onRun: () => {},
          onChoose: () => {},
          onOpenPair: () => {},
        }),
      ),
    );
    expect(shown).toContain('The logs could not be read.');
    expect(shown).not.toContain('No runs yet');
  });

  it('hides the score on hover only where Compare takes its place', () => {
    const recent = (log: string | null): RecentRun => ({
      key: log ?? 'failed',
      open: log ? { log } : { id: 1 },
      evalId: 'tau2_retail',
      agent: 'support',
      when: Date.parse('2026-12-20T10:00:00Z'),
      state: log ? 'done' : 'failed',
      result: log ? { ...tau2, log } : null,
      run: null,
    });
    const html = renderToStaticMarkup(
      createElement(Sidebar, {
        section: 'run',
        onSection: () => {},
        repo: '/repo',
        recent: ['/repo'],
        onPick: () => {},
        onChoose: () => {},
        onForget: () => {},
        onClose: () => {},
        agentCount: 1,
        runs: [recent('/paired'), recent('/alone'), recent(null)],
        shown: null,
        onOpenRun: () => {},
        titleOf: (id) => id,
        partnerOf: (log) => (log === '/paired' ? '/other' : null),
        onCompare: () => {},
        status: null,
        checking: false,
        onCheck: () => {},
        onPoll: () => Promise.resolve(),
        onConnected: () => Promise.resolve(),
      }),
    );
    expect(html.match(/class="recent-item[^"]*"/g)).toEqual([
      'class="recent-item has-compare"',
      'class="recent-item"',
      'class="recent-item"',
    ]);
  });

  it('counts the tasks that failed and those not graded apart', () => {
    const run: SessionRun = {
      id: 9,
      evalId: 'tau2_retail',
      agent: 'support',
      agentModel: null,
      tasks: 3,
      userModel: null,
      grader: null,
      how: RUN_HOW,
      repo: '/repo',
      startedAt: Date.now(),
      finishedAt: Date.now(),
      outcome: null,
      progress: { ...STARTING, tasks: 3, done: 3, errors: 1 },
      tiles: [],
      timing: NOT_TIMED,
      expected: null,
    };
    const failed: RunResult = { ...tau2, scores: [], graded: 0, likely: null, errors: ['timeout'] };
    run.outcome = { ok: true, value: failed };
    const shown = text(
      renderToStaticMarkup(
        createElement(RunCard, {
          run,
          result: failed,
          entry,
          openRepo: '/repo',
          onAgain: () => {},
          onMore: () => {},
          onOther: () => {},
        }),
      ),
    );
    expect(shown).toContain('No score 1 failed, 2 not graded');
    expect(shown).not.toContain('its one task failed');
  });
});

describe('How an eval works', () => {
  it('has the steps in order, and is opened from where a task is first said', () => {
    const shown = text(renderToStaticMarkup(createElement(HowDialog, { onClose: () => {} })));
    const steps = ['Task', 'Answer', 'Grade', 'Score', 'Range'].map((s) => shown.indexOf(` ${s} `));
    expect(steps).toEqual([...steps].sort((a, b) => a - b));
    expect(steps).not.toContain(-1);
    const tasks: RunResult['tasks'] = [{ id: '1', outcome: 'correct', epoch: null }];
    const details = renderToStaticMarkup(
      createElement(RunDetails, { result: { ...tau2, tasks }, repo: '/repo' }),
    );
    expect(text(details)).toContain('Open one to see its answer and grade. How an eval works');
  });
});

describe('a task by its question', () => {
  it('has its id too when another task asks the same', () => {
    const named = (repeated: boolean) =>
      renderToStaticMarkup(
        createElement(Asks, { asked: { question: 'Pay the bill.', repeated }, id: '17' }),
      );
    expect(named(true)).toBe('Pay the bill.<code>17</code>');
    expect(named(false)).toBe('Pay the bill.');
  });
});

describe("an eval's panel", () => {
  it('says when a newer run than the one it shows has no score', () => {
    const panel = (runs: RunResult[]) =>
      text(
        renderToStaticMarkup(
          createElement(EvalDetail, { entry, runs, onRun: () => {}, onClose: () => {} }),
        ),
      );
    const none: RunResult = { ...tau2, scores: [], graded: 0, likely: null, errors: ['timeout'] };
    expect(panel([none, tau2])).toContain('Your newest run with a score');
    expect(panel([tau2, none])).toContain('Your newest run ');
    expect(panel([tau2, none])).not.toContain('with a score');
    expect(panel([none])).not.toContain('Your newest run');
  });
});

describe('CompareView task by task', () => {
  const page = (a: RunResult, b: RunResult) =>
    text(
      renderToStaticMarkup(
        createElement(CompareView, {
          a,
          b,
          runs: [a, b],
          entry,
          onPick: () => {},
          onBack: () => {},
          backLabel: 'Every run',
          onOpenRun: () => {},
          repo: '/repo',
        }),
      ),
    );
  const other: RunResult = { ...tau2, agent: 'billing', log: '/repo/.gg-eval/logs/y.eval' };

  it('counts and lists the tasks they ended differently, by id', () => {
    const shown = page(
      {
        ...tau2,
        tasks: [
          { id: '17', outcome: 'correct', epoch: null },
          { id: '4', outcome: 'incorrect', epoch: null },
        ],
      },
      {
        ...other,
        tasks: [
          { id: '17', outcome: 'correct', epoch: null },
          { id: '4', outcome: 'error', epoch: null },
        ],
      },
    );
    expect(shown).toContain('Both ran the same 2 tasks.');
    expect(shown).toMatch(/Both right 1 Only support right 0 Only billing right 0 Neither right 1/);
    expect(shown).toContain('Where they differ 1 of 2 tasks');
    expect(shown).toMatch(/Task support billing 4 wrong failed/);
  });

  it("says plainly when a run doesn't record its tasks", () => {
    const html = renderToStaticMarkup(
      createElement(CompareView, {
        a: { ...tau2, tasks: [{ id: '1', outcome: 'correct', epoch: null }] },
        b: other,
        runs: [],
        entry,
        onPick: () => {},
        onBack: () => {},
        backLabel: 'Every run',
        onOpenRun: () => {},
        repo: '/repo',
      }),
    );
    expect(text(html)).toContain('There are no tasks recorded for billing');
    expect(html).not.toMatch(/role="alert"|message-error/);
    expect(html).not.toContain('task-counts');
  });
});

const NO_MODELS = { agentKeyProblem: null, keys: [], local: [] };

const usable = (...names: string[]) => {
  const one = (name: string) =>
    names.includes(name)
      ? { found: true, version: '1', signedIn: true, billing: 'plan' as const }
      : { found: false, version: null, signedIn: null, billing: null };
  return { claude: one('claude'), codex: one('codex') };
};

describe('CliSteps', () => {
  const guide = (clis: Status['clis'], more: { need?: ('claude' | 'codex')[] } = {}) =>
    renderToStaticMarkup(createElement(CliSteps, { clis, ...more }));
  const marks = (html: string) => [...html.matchAll(/guide-step (\w+)/g)].map((m) => m[1]);

  it('starts with installing Claude Code or Codex', () => {
    const html = guide(usable());
    expect(text(html)).toContain("with the account you're signed in to");
    expect(text(html)).toContain('Get Claude Code');
    expect(text(html)).toContain('Get Codex');
    expect(marks(html)).toEqual(['now', 'later', 'later']);
  });

  it('says where to sign in to one that is installed', () => {
    const html = guide({
      ...usable(),
      codex: { found: true, version: '1', signedIn: false, billing: null },
    });
    expect(marks(html)).toEqual(['done', 'now', 'later']);
    expect(text(html)).toContain('Codex installed');
    expect(html).toContain('<code>codex</code>');
    expect(html).not.toContain('<code>claude</code>');
  });

  it('offers the other when the one installed is signed out and either would do', () => {
    const out = {
      ...usable(),
      claude: { found: true, version: '1', signedIn: false, billing: null },
    };
    expect(text(guide(out))).toContain('Or get Codex instead.');
    expect(text(guide(out, { need: ['claude'] }))).not.toContain('Codex instead');
    const both = { ...out, codex: { found: true, version: '1', signedIn: false, billing: null } };
    expect(text(guide(both))).not.toContain('instead');
  });

  it('asks only for the one a run needs', () => {
    const html = guide(usable('codex'), { need: ['claude'] });
    expect(marks(html)).toEqual(['now', 'later', 'later']);
    expect(text(html)).toContain('Get Claude Code');
    expect(text(html)).not.toContain('Get Codex');
  });

  it('turns green with what can be used', () => {
    const html = guide(usable('claude'));
    expect(marks(html)).toEqual(['done', 'done', 'done']);
    expect(text(html)).toContain('Claude Code ready');
  });
});

describe('ConnectModel', () => {
  const screen = (
    status: Partial<Status>,
    more: { onHide?: () => void; need?: ('claude' | 'codex')[] } = {},
  ) =>
    renderToStaticMarkup(
      createElement(ConnectModel, {
        status: { ok: true, value: { ...NO_MODELS, version: '0.1.0', clis: usable(), ...status } },
        checking: false,
        onCheck: () => {},
        onPoll: () => Promise.resolve(),
        onChanged: () => Promise.resolve(),
        ...more,
      }),
    );
  const OLLAMA = { name: 'Ollama', address: '127.0.0.1:1', models: ['ollama/a'], problem: null };

  it('offers every way to connect as equals, with none open', () => {
    const html = screen({});
    const ways = [...html.matchAll(/data-way="(\w+)" class="connect-way" aria-expanded="(\w+)"/g)];
    expect(ways.map((m) => [m[1], m[2]])).toEqual([
      ['cli', 'false'],
      ['key', 'false'],
      ['local', 'false'],
      ['server', 'false'],
    ]);
    expect(html).not.toContain('Done');
  });

  it('can be put away once anything is connected', () => {
    const html = screen({ local: [OLLAMA] }, { onHide: () => {} });
    expect(text(html)).toContain('Found running at 127.0.0.1:1, with 1 model.');
    expect(text(html)).toContain('Done');
    expect(html).not.toContain('Remove');
  });

  it('says what a run needs that nothing else can do, and shows that', () => {
    const more = { onHide: () => {}, need: ['claude' as const] };
    const html = screen({ local: [OLLAMA] }, more);
    expect(text(html)).toContain('This run needs Claude Code');
    expect(html).toMatch(/data-way="cli" class="connect-way" aria-expanded="true"/);
    expect(text(html)).toContain('Get Claude Code');
    expect(text(html)).not.toContain('Get Codex');
    expect(text(html)).not.toContain('Done');
  });

  it('says only what a key is for, and that it is encrypted only where it can be', async () => {
    const { KeyForm } = await import('../src/renderer/ConnectModel');
    const form = (saves: boolean) =>
      text(
        renderToStaticMarkup(
          createElement(KeyForm, {
            status: {
              ...{ ...NO_MODELS, version: '1', clis: usable() },
              added: { saves, keys: [], servers: [] },
            },
            provider: null,
            onSaved: () => Promise.resolve(),
          }),
        ),
      );
    expect(form(true)).toContain(
      "Saved encrypted on this computer. gg-eval never gives it to your agent's code.",
    );
    expect(form(false)).not.toMatch(/encrypted|Saved/);
    expect(form(false)).toContain('forgets it when you close the app');
    expect(text(screen({}))).toContain(
      'Some evals need a model to grade answers or play a customer. Connect as many as you like.',
    );
  });

  it('says which server here wants its key, and starts the form for it with its address', async () => {
    const { LocalHelp, ServerForm } = await import('../src/renderer/ConnectModel');
    const locked = {
      ...{ name: 'Server on port 8000', address: '127.0.0.1:8000', models: [] },
      ...{ problem: 'It wants its API key.', needsKey: true as const },
    };
    const value = { ...NO_MODELS, version: '1', clis: usable(), local: [locked] };
    const help = text(
      renderToStaticMarkup(createElement(LocalHelp, { status: value, onAdd: () => {} })),
    );
    expect(help).toContain('Server on port 8000 is running, but needs its API key.');
    expect(help).toContain('Add its key');
    // For a program that isn't found.
    expect(help).toContain("If yours doesn't, add its address");
    expect(help).not.toContain('Start one of these');
    const onSaved = () => Promise.resolve();
    const form = renderToStaticMarkup(
      createElement(ServerForm, { server: null, start: locked, onSaved }),
    );
    expect(form).toContain('value="Server on port 8000"');
    expect(form).toContain('value="http://127.0.0.1:8000/v1"');
  });

  it("says what is wrong with an engine that doesn't answer", () => {
    const html = renderToStaticMarkup(
      createElement(ConnectModel, {
        status: { ok: false, reason: 'engine', error: 'It broke.' },
        checking: false,
        onCheck: () => {},
        onPoll: () => Promise.resolve(),
        onChanged: () => Promise.resolve(),
      }),
    );
    expect(text(html)).toContain('It broke.');
    expect(text(html)).toContain('Check again');
  });
});

describe("the Run card's Start and the menu bar's", () => {
  const qa: CatalogEntry = {
    ...entry,
    id: 'simpleqa_verified',
    title: 'SimpleQA Verified',
    kind: 'question',
    publishedGrader: 'openai/gpt-4.1-2025-04-14',
    publishedUserModel: null,
  };
  const attack: CatalogEntry = { ...entry, id: 'attack', couldLookAdversarial: 'It attacks.' };
  const card = (o: {
    evalId: string;
    clis: string[];
    agent?: string | null;
    models?: Partial<Status>;
    results?: RunResult[];
    draft?: Partial<Draft>;
  }) =>
    renderToStaticMarkup(
      createElement(Composer, {
        starting: false,
        repo: '/repo',
        recent: ['/repo'],
        onOpenRepo: () => {},
        onChooseRepo: () => {},
        found: null,
        finding: null,
        onFindAgain: () => {},
        onAdd: () => Promise.resolve(null),
        onAgents: () => {},
        agents: [
          { name: 'research', hint: 'python', type: 'python', model: null },
          { name: 'support', id: 'now', hint: 'python', type: 'python', model: null },
        ],
        catalog: { ok: true, value: [entry, qa, attack] },
        onReloadCatalog: () => {},
        choice: { agent: o.agent === undefined ? 'support' : o.agent, evalId: o.evalId },
        onChoice: () => {},
        draft: {
          tasks: 5,
          customers: {},
          graders: {},
          agentsOn: {},
          agentModels: {},
          runsOn: {},
          agentsChecked: {},
          ...o.draft,
        },
        onDraft: () => {},
        results: o.results ?? [],
        suggestions: null,
        asking: false,
        onSuggest: () => {},
        status: {
          ok: true,
          value: { ...NO_MODELS, version: '1', clis: usable(...o.clis), ...o.models },
        },
        checking: false,
        onCheck: () => {},
        onPoll: () => Promise.resolve(),
        running: false,
        onShowRunning: () => {},
        onStart: () => {},
        onCanStart: () => {},
      } as never),
    );
  const startEnabled = (html: string) => {
    expect(html).toContain('<button type="submit" class="go"');
    return !/<button type="submit" class="go" disabled=""/.test(html);
  };

  it('gives the menu the way to start exactly when the card can start', () => {
    const start = () => {};
    expect(menuStart(true, start)).toBe(start);
    expect(menuStart(false, start)).toBeNull();
  });

  it('says what a task is, and how long the run may take once an earlier one can tell', () => {
    const clis = ['claude'];
    const first = text(card({ evalId: 'simpleqa_verified', clis }));
    expect(first).toContain('questions for your agent. How an eval works');
    expect(first).not.toContain('Time for');
    const results = [{ ...tau2, evalId: 'simpleqa_verified', seconds: 300 }];
    const again = text(card({ evalId: 'simpleqa_verified', clis, results }));
    expect(again).toMatch(/Time for 5 tasks about 5 min from your run on Dec 20/);
  });

  it("doesn't wait for Claude Code or Codex for a run that needs neither", () => {
    // τ²-bench checks the work itself.
    expect(startEnabled(card({ evalId: 'tau2_retail', clis: [] }))).toBe(true);
  });

  it('says that it waits for the Claude Code that is to play the customer', () => {
    const draft = { customers: { tau2_retail: 'claude-code/claude-sonnet-5-5' } };
    const without = card({ evalId: 'tau2_retail', clis: ['codex'], draft });
    expect(startEnabled(without)).toBe(false);
    expect(text(without)).toContain('Waiting for Claude Code');
    expect(text(without)).toContain('This run needs Claude Code');
    const html = card({ evalId: 'tau2_retail', clis: ['claude'], draft });
    expect(startEnabled(html)).toBe(true);
  });

  it('offers the model that is connected in one click, and no way that looks stuck', () => {
    const local = [
      { name: 'Ollama', address: '127.0.0.1:1', models: ['ollama/qwen4'], problem: null },
    ];
    const html = card({ evalId: 'simpleqa_verified', clis: [], models: { local } });
    expect(text(html)).toContain('Use qwen4 in Ollama');
    expect(text(html)).toContain('Choose a grader');
    expect(html).not.toContain('connect-ways');
    expect(html).not.toContain('model-problem');
    expect(text(html)).not.toMatch(/Set up|isn't installed|Waiting for/);
  });

  it('asks for a model to be connected when there is none', () => {
    const html = card({ evalId: 'simpleqa_verified', clis: [] });
    expect(html).toContain('connect-ways');
    expect(text(html)).toContain('No model is connected yet.');
  });

  it('takes what was confirmed of an agent for that agent in that folder alone, whatever its name', () => {
    const ticked = (id: string, folder = '/repo', on: 'local' | 'api-key' = 'local') =>
      /<input type="checkbox"[^>]* checked=""/.test(
        card({
          evalId: 'attack',
          clis: [],
          draft: {
            runsOn: { attack: on },
            agentsChecked: { [checkedKey(folder, { name: 'support', id }, on)]: true },
          },
        }),
      );
    expect(ticked('now')).toBe(true);
    expect(ticked('before')).toBe(false);
    expect(ticked('now', '/repo', 'api-key')).toBe(true);
    // The same agent, by its name and id, in another folder.
    expect(ticked('now', '/other')).toBe(false);
    expect(ticked('now', '/other', 'api-key')).toBe(false);
  });

  it('holds Start while one is needed and neither is ready', () => {
    expect(startEnabled(card({ evalId: 'simpleqa_verified', clis: [] }))).toBe(false);
    expect(startEnabled(card({ evalId: 'simpleqa_verified', clis: ['claude'] }))).toBe(true);
    expect(startEnabled(card({ evalId: 'simpleqa_verified', clis: ['claude'], agent: null }))).toBe(
      false,
    );
  });
});

describe('what a run was kept to', () => {
  it('says of an agent that chooses its own model that the person confirmed it', async () => {
    const { ranOnWords } = await import('../src/renderer/RunDetails');
    expect(ranOnWords({ runOn: 'local', agentOn: null })).toBe(
      'Models on this computer. For the agent, as you confirmed.',
    );
    expect(ranOnWords({ runOn: 'api-key', agentOn: 'api-key' })).not.toMatch(/confirmed/);
  });
});

describe('the grader on the run card', () => {
  const card = (result: RunResult) =>
    text(
      renderToStaticMarkup(
        createElement(RunCard, {
          run: null,
          result,
          entry,
          openRepo: '/repo',
          onAgain: () => {},
          onMore: () => {},
          onOther: () => {},
        }),
      ),
    );
  const qa: RunResult = {
    ...tau2,
    evalId: 'simpleqa_verified',
    grader: 'claude-code/claude-sonnet-5-5',
    publishedGrader: 'openai/gpt-4.1-2025-04-14',
    userModel: null,
    publishedUserModel: null,
  };

  it("says in a line when the grader isn't the published one", () => {
    expect(card(qa)).toContain(
      'were graded by openai/gpt-4.1-2025-04-14, so yours may not be comparable.',
    );
  });

  it('says nothing with the published grader, or for an eval that checks the work itself', () => {
    expect(card({ ...qa, grader: 'openai/gpt-4.1-2025-04-14' })).not.toContain('were graded by');
    expect(card(tau2)).not.toContain('were graded by');
  });
});

describe("a run's tasks", () => {
  const withTasks = (n: number): RunResult => ({
    ...tau2,
    tasks: Array.from({ length: n }, (_, i) => ({
      id: `task-${String(i)}`,
      outcome: i % 2 ? 'incorrect' : 'correct',
      epoch: null,
    })),
  });

  it('lists each task as a disclosure that opens to it, by its place until its question is read', () => {
    const html = renderToStaticMarkup(
      createElement(RunDetails, { result: withTasks(3), repo: '/repo' }),
    );
    expect(text(html)).toContain('Tasks');
    expect(html.match(/<details class="task-row">/g)).toHaveLength(3);
    expect(html.match(/<summary>/g)).toHaveLength(3);
    expect(text(html)).toContain('Task 2 wrong');
    expect(html).not.toContain('task-1');
    // A closed row's task isn't in the page: a run of a thousand tasks would put each in it.
    expect(text(html)).not.toContain("Reading the run's log…");
    expect(html).not.toContain('task-body');
    expect(text(html)).toContain('Show in folder');
  });

  it('shows the first 20 tasks of a long run, and the rest from a button', () => {
    const html = renderToStaticMarkup(
      createElement(RunDetails, { result: withTasks(25), repo: '/repo' }),
    );
    expect(html.match(/<details class="task-row">/g)).toHaveLength(20);
    expect(text(html)).toContain('Show all 25 tasks');
  });

  it("has no task list for a run whose tasks weren't kept", () => {
    const html = renderToStaticMarkup(createElement(RunDetails, { result: tau2, repo: '/repo' }));
    expect(html).not.toContain('task-row');
  });

  const t = (s: string, cut = false) => ({ text: s, cut });
  const task: TaskTranscript = {
    id: '7',
    epoch: 1,
    outcome: 'incorrect',
    leftOut: false,
    input: t('What is <b>1</b> plus 1? See https://example.com'),
    answer: t(`**3** ${'x'.repeat(20)}`, true),
    target: t('2'),
    score: { value: t('I'), answer: t('3'), explanation: t('3 is not 2.'), graderReply: t('B') },
    error: null,
    tokens: [
      { who: 'claude-code/claude-sonnet-5-5', total: 26214 },
      { who: 'bot', total: 12 },
    ],
    steps: [
      { role: 'user', text: t('What is 1 plus 1?'), toolCalls: [], tool: null, error: null },
      {
        role: 'assistant',
        text: t('Adding.'),
        toolCalls: [{ name: 'calculate', arguments: t('{"expression": "1 + 1"}') }],
        tool: null,
        error: null,
      },
      {
        role: 'tool',
        text: t(Array.from({ length: 30 }, (_, i) => `line ${String(i)}`).join('\n')),
        toolCalls: [],
        tool: 'calculate',
        error: t('It timed out.'),
      },
    ],
    stepsCut: true,
    stepsRecorded: false,
    stepsNotKept: false,
  };

  it('shows the question, answer, expected answer, grade and reason, as plain text only', () => {
    const html = renderToStaticMarkup(createElement(Transcript, { task }));
    for (const said of [
      'Question',
      "Agent's answer",
      'Expected',
      'Grade wrong',
      "Grader's reason 3 is not 2.",
      'Tokens claude-code/claude-sonnet-5-5 26,214, bot 12',
      'Cut at 20,000 characters. The log has the rest.',
    ])
      expect(text(html)).toContain(said);
    // Model output never becomes markup or a link.
    expect(html).toContain('What is &lt;b&gt;1&lt;/b&gt; plus 1?');
    expect(html).not.toContain('<b>');
    expect(html).not.toContain('<a ');
    expect(html).toContain('**3**');
  });

  it('says why a task failed, with the whole error to open', () => {
    const failed = { ...task, failure: NO_KEY, error: { text: KEYLESS, cut: false } };
    const html = renderToStaticMarkup(createElement(Transcript, { task: failed }));
    expect(text(html)).toContain(`Error ${NO_KEY.reason} ${NO_KEY.help} Full error Traceback`);
    expect(html).toContain('<details><summary>Full error</summary>');
  });

  it('keeps the steps in a closed disclosure, with tool calls, results and errors', () => {
    const html = renderToStaticMarkup(createElement(Transcript, { task }));
    const steps = html.slice(html.indexOf('<details class="disclosure task-steps">'));
    expect(steps.startsWith('<details class="disclosure task-steps">')).toBe(true);
    expect(text(steps)).toContain('Steps (3 shown)');
    expect(text(steps)).toContain('Calls calculate {&quot;expression&quot;: &quot;1 + 1&quot;}');
    expect(text(steps)).toContain('Tool calculate');
    expect(text(steps)).toContain('Failed It timed out.');
    expect(text(steps)).toContain("Some messages aren't shown here. The log has them all.");
    // A long text scrolls in a box that the keyboard can reach.
    expect(steps).toContain(
      '<section class="log-box" aria-label="Step 3, Tool, task 7" tabindex="0">',
    );
    // Each scrolling box is named for what it holds, and no two alike.
    const labels = [...html.matchAll(/<section class="log-box" aria-label="([^"]*)"/g)].map(
      (m) => m[1],
    );
    expect(new Set(labels).size).toBe(labels.length);
  });

  it('says when steps were dropped as they were recorded, even if none are left', () => {
    const dropped = {
      ...task,
      steps: [],
      stepsCut: false,
      stepsRecorded: true,
      stepsNotKept: true,
    };
    const html = renderToStaticMarkup(createElement(Transcript, { task: dropped }));
    expect(text(html)).toContain("Some steps went over gg-eval's limits and weren't kept.");
    expect(text(html)).not.toContain('The log has them');
    expect(text(html)).not.toContain('shown here');
    const long = { ...task.steps[1], text: t('x'.repeat(20), true) } as TaskStep;
    const cut = renderToStaticMarkup(
      createElement(Transcript, { task: { ...task, steps: [long], stepsRecorded: true } }),
    );
    expect(text(cut)).toContain('Cut at 20,000 characters.');
  });

  it('tells steps the log has but the app leaves out from those never kept', () => {
    const recorded = { ...task, stepsCut: true, stepsRecorded: true, stepsNotKept: false };
    const html = renderToStaticMarkup(createElement(Transcript, { task: recorded }));
    expect(text(html)).toContain("Some steps aren't shown here. The log has them.");
    expect(text(html)).not.toContain("weren't kept");
  });

  it('shows a step whose text was cut, and says so, even if what is left is blank', () => {
    const blank = { ...task.steps[1], text: t(' '.repeat(20_000), true) } as TaskStep;
    const html = renderToStaticMarkup(
      createElement(Transcript, { task: { ...task, steps: [blank], stepsRecorded: true } }),
    );
    expect(html).toContain(' '.repeat(20_000));
    expect(text(html)).toContain('Cut at 20,000 characters.');
  });

  it("shows the grader's reply where its reason is empty", () => {
    const score = { value: t('I'), answer: t('3'), explanation: t(' '), graderReply: t('B') };
    const html = renderToStaticMarkup(createElement(Transcript, { task: { ...task, score } }));
    expect(text(html)).toContain("Grader's reply B");
  });

  it("shows the grader's reply where it gives no reason", () => {
    const reason = renderToStaticMarkup(createElement(Transcript, { task }));
    expect(text(reason)).not.toContain("Grader's reply");
    const score = { value: t('I'), answer: t('3'), explanation: null, graderReply: t('B') };
    const html = renderToStaticMarkup(createElement(Transcript, { task: { ...task, score } }));
    expect(text(html)).toContain("Grader's reply B");
    expect(text(html)).not.toContain("Grader's reason");
  });

  it("says when the task didn't answer, and why it failed", () => {
    const failed: TaskTranscript = {
      ...task,
      outcome: 'error',
      answer: null,
      score: null,
      error: t('bot failed: no key'),
      tokens: [],
      steps: [],
      stepsCut: false,
    };
    const html = renderToStaticMarkup(createElement(Transcript, { task: failed }));
    expect(text(html)).toContain("Agent's answer No answer.");
    expect(text(html)).toContain('Error bot failed: no key');
    expect(text(html)).not.toContain('Tokens');
    expect(html).not.toContain('task-steps');
  });
});

describe("a task's row, opened", () => {
  const task = { id: '7', outcome: 'correct' as const, epoch: null };

  it('offers to try again after a read that failed', () => {
    const html = renderToStaticMarkup(
      createElement(TaskBody, {
        task,
        read: { ok: false, reason: 'engine', error: 'The engine took too long.' },
        onRetry: () => undefined,
      }),
    );
    expect(text(html)).toContain('The engine took too long.');
    expect(text(html)).toContain('Try again');
  });

  it('calls a customer the customer', () => {
    const html = renderToStaticMarkup(
      createElement(Transcript, {
        task: {
          id: '0',
          epoch: 1,
          outcome: 'correct',
          leftOut: false,
          input: { text: 'Hi.', cut: false },
          answer: { text: 'Hello.', cut: false },
          target: null,
          score: null,
          error: null,
          tokens: [],
          steps: [
            {
              role: 'customer',
              text: { text: 'Hi.', cut: false },
              toolCalls: [],
              tool: null,
              error: null,
            },
          ],
          stepsCut: false,
          stepsRecorded: false,
          stepsNotKept: false,
        },
      }),
    );
    expect(text(html)).toContain('Customer Hi.');
  });
});

describe('sharing a result', () => {
  it('is offered for a finished run, and not while one runs', () => {
    const html = renderToStaticMarkup(
      createElement(RunCard, {
        run: null,
        result: tau2,
        entry,
        openRepo: '/Users/me/my-repo',
        onAgain: () => {},
        onMore: () => {},
        onOther: () => {},
      }),
    );
    expect(text(html)).toContain('Share…');
  });

  it('lists what goes in, with the repository left out until it is ticked', () => {
    const html = renderToStaticMarkup(
      createElement(ShareDialog, { result: tau2, repo: '/Users/me/my-repo', onClose: () => {} }),
    );
    for (const said of [
      "The eval's name and version",
      "Each task's id and how it ended",
      "The repository's name, my-repo",
      "Never included: the questions, the agent's answers and steps",
    ])
      expect(text(html)).toContain(said);
    // Off, and held while the first preview is made.
    expect(html).toMatch(/<input type="checkbox" disabled=""\/>/);
    expect(html).not.toContain('/Users/me');
    expect(html).toContain('aria-labelledby="share-title"');
  });

  it('names the repository in the list as the file would', () => {
    const odd = '/Users/me/private-client\\public';
    const html = renderToStaticMarkup(
      createElement(ShareDialog, { result: tau2, repo: odd, onClose: () => {} }),
    );
    const named = sharedRun(tau2, null, null, odd, { repository: true }).repository;
    expect(named).toBe('public');
    expect(text(html)).toContain(`The repository's name, ${named ?? ''}`);
  });

  it('holds the choices and Save while a preview is made or a page saved', () => {
    const preview = { ok: true as const, value: { token: 't', html: '', fileName: 'x.html' } };
    expect(shareControls('loading', null)).toEqual({ choose: false, save: false });
    expect(shareControls(preview, null)).toEqual({ choose: true, save: true });
    expect(shareControls(preview, 'loading')).toEqual({ choose: false, save: false });
    // With the new preview made after a save, cancelled or not.
    expect(shareControls(preview, { ok: true, value: null })).toEqual({ choose: true, save: true });
    expect(shareControls(preview, { ok: true, value: 'x.html' })).toEqual({
      choose: true,
      save: true,
    });
    expect(shareControls({ ok: false, reason: 'engine', error: 'x' }, null)).toEqual({
      choose: true,
      save: false,
    });
  });
});
