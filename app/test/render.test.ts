import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import { sharedRun } from '../src/main/share';
import { advance, STARTING } from '../src/renderer/progress';
import type { RecentRun, SessionRun } from '../src/renderer/recent';
import { countsOf, nextTiles } from '../src/renderer/task-tiles';
import {
  type CatalogEntry,
  type ContainerCheck,
  RUN_HOW,
  type RunOn,
  type RunProgress,
  type RunResult,
  type Status,
  type TaskCount,
  type TaskStep,
  type TaskTranscript,
} from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
let RunDetails: typeof import('../src/renderer/RunDetails').RunDetails;
let RunCard: typeof import('../src/renderer/RunCard').RunCard;
let Sidebar: typeof import('../src/renderer/Sidebar').Sidebar;
let CompareView: typeof import('../src/renderer/CompareView').CompareView;
let AgentsView: typeof import('../src/renderer/AgentsView').AgentsView;
let ResultsView: typeof import('../src/renderer/ResultsView').ResultsView;
let ConnectModel: typeof import('../src/renderer/ConnectModel').ConnectModel;
let CliSteps: typeof import('../src/renderer/SetupGuide').CliSteps;
let Composer: typeof import('../src/renderer/Composer').Composer;
let menuStart: typeof import('../src/renderer/Composer').menuStart;
let BeforeRunNotes: typeof import('../src/renderer/BeforeRun').BeforeRunNotes;
let Transcript: typeof import('../src/renderer/RunTasks').Transcript;
let TaskBody: typeof import('../src/renderer/RunTasks').TaskBody;
let ShareDialog: typeof import('../src/renderer/ShareDialog').ShareDialog;
let shareControls: typeof import('../src/renderer/ShareDialog').shareControls;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ RunDetails } = await import('../src/renderer/RunDetails'));
  ({ RunCard } = await import('../src/renderer/RunCard'));
  ({ Sidebar } = await import('../src/renderer/Sidebar'));
  ({ CompareView } = await import('../src/renderer/CompareView'));
  ({ ConnectModel } = await import('../src/renderer/ConnectModel'));
  ({ CliSteps } = await import('../src/renderer/SetupGuide'));
  ({ Composer, menuStart } = await import('../src/renderer/Composer'));
  ({ BeforeRunNotes } = await import('../src/renderer/BeforeRun'));
  ({ AgentsView } = await import('../src/renderer/AgentsView'));
  ({ ResultsView } = await import('../src/renderer/ResultsView'));
  ({ Transcript, TaskBody } = await import('../src/renderer/RunTasks'));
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
  warnings: [],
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
  beforeRun: null,
};

const text = (html: string) =>
  html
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

describe('RunCard', () => {
  const card = (run: SessionRun | null, result: RunResult | null) =>
    renderToStaticMarkup(
      createElement(RunCard, {
        run,
        result,
        entry,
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
    expect(shown).toContain('likely 23% to 88%. 2 of 2 published scores are inside that range.');
    // 60% goes after both published scores.
    expect(shown.indexOf('GPT-5 ')).toBeLessThan(shown.indexOf('support 3 of 5 correct'));
    expect(shown).toContain('Run 20 tasks');
    expect([tiles(html, 'correct'), tiles(html, 'wrong')]).toEqual([3, 2]);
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
      errors: ["AgentError('no answer')", "AgentError('no answer')"],
    };
    const shown = text(card(null, failed));
    expect(shown).toContain('No score all 2 tasks failed');
    expect(shown).toContain(
      "All 2 tasks failed, so there is no score. The first failure said: AgentError('no answer')",
    );
    expect(shown).not.toContain('0 of 0');
  });

  it('says how far a stopped run got, and gives no score', () => {
    const run = going(task(2, 1));
    run.outcome = { ok: false, reason: 'cancelled', error: 'Stopped.' };
    const shown = text(card(run, null));
    expect(shown).toContain('3 of 8 done when it stopped');
    expect(shown).not.toMatch(/likely|Cancel|Copy/);
    expect(shown).toContain('Run again');
  });

  it('shows what is left of a stopped run in containers, and its folder', () => {
    const run = going(task(2, 1));
    const error = 'Stopped before the end. Its containers may still be there.';
    run.outcome = { ok: false, reason: 'cancelled', error, log: '/repo/.gg-eval/harbor/a-job' };
    const shown = text(card(run, null));
    expect(shown).toContain(`${error} /repo/.gg-eval/harbor/a-job Copy Show in`);
  });

  it('says how many images are here while they are downloaded', () => {
    const html = card(going({ event: 'images', done: 3, images: 14 }), null);
    expect(text(html)).toContain('before anything is billed: 3 of 14 are here');
    expect(text(card(going(), null))).toContain('Loading the eval');
  });

  it("shows a finished run's warnings before its score's details", () => {
    const shown = text(card(null, { ...tau2, warnings: ['Remove the container c1.'] }));
    expect(shown.indexOf('Remove the container c1.')).toBeGreaterThan(-1);
    expect(shown.indexOf('Remove the container c1.')).toBeLessThan(shown.indexOf('Details'));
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
        }),
      ),
    );

  it('names two agents and says when their ranges overlap', () => {
    const shown = compare(tau2, { ...tau2, agent: 'billing', log: '/repo/.gg-eval/logs/y.eval' });
    expect(shown).toContain('support against billing on τ²-bench retail');
    expect(shown).toContain(
      "The ranges overlap, so these runs can't tell support and billing apart.",
    );
    expect(shown).toMatch(/Tasks graded 5 5/);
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
          finding: false,
          results: [tau2],
          resultsFailed: null,
          catalog: [entry],
          open: null,
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
          onSuggest: () => {},
          onRun: () => {},
          onChoose: () => {},
          onOpenPair: () => {},
        }),
      ),
    );
    expect(shown).toContain('1 saved in gg-eval.yaml, 2 more found');
    expect(shown).toContain('Save all 2');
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
          finding: false,
          results: [],
          resultsFailed: null,
          catalog: [],
          open: null,
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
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
  // The text of each button, to tell a button from a sentence.
  const pairButtons = (agents: string[]) =>
    renderToStaticMarkup(
      createElement(ResultsView, {
        repo: '/repo',
        results: { ok: true, value: [tau2] },
        agents,
        catalog: [entry],
        place: { at: 'pair', agent: 'support', evalId: 'tau2_retail' },
        onPlace: () => {},
        onReload: () => {},
        onChoose: () => {},
        onSection: () => {},
        onCompose: () => {},
        onOpenRun: () => {},
      }),
    )
      .split('<button')
      .slice(1)
      .map((part) => text(`<x${part.split('</button>')[0]}`).trim());

  it('offers Run it again only for an agent that is still saved', () => {
    expect(pairButtons(['support'])).toContain('Run it again');
    expect(pairButtons(['research'])).not.toContain('Run it again');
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
          finding: false,
          results: [],
          resultsFailed: { ok: false, reason: 'engine', error: 'The logs could not be read.' },
          catalog: [entry],
          open: 'support',
          onOpen: () => {},
          onFindAgain: () => {},
          onAdd: async () => null,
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
    expect(text(html)).toContain('your own subscription');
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
    expect(form(true)).toContain('Saved on this computer, encrypted');
    expect(form(false)).not.toMatch(/encrypted|Saved/);
    expect(form(false)).toContain('keeps it only until you close it');
    expect(text(screen({}))).toContain(
      'Some evals need a model to grade answers or play a customer. Connect as many as you like.',
    );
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
  const inContainers: CatalogEntry = {
    ...entry,
    id: 'terminal_bench_4_1_cpu',
    title: 'Terminal-Bench 4.1 CPU-only',
    kind: 'container',
    publishedUserModel: null,
    note: null,
    differs: 'One attempt at each task.',
    publishedTasks: '66 tasks, with three that need a GPU',
    couldLookAdversarial: 'Some of its tasks are about security.',
    beforeRun: { what: 'Use a separate key.', why: 'It goes on the command line.' },
  };
  const card = (o: {
    evalId: string;
    clis: string[];
    agent?: string | null;
    runOn?: RunOn;
    models?: Partial<Status>;
  }) =>
    renderToStaticMarkup(
      createElement(Composer, {
        starting: false,
        repo: '/repo',
        recent: ['/repo'],
        onOpenRepo: () => {},
        onChooseRepo: () => {},
        found: null,
        finding: false,
        onFindAgain: () => {},
        onAdd: () => Promise.resolve(null),
        onAgents: () => {},
        agents: [
          { name: 'research', hint: 'python', type: 'python', model: null },
          { name: 'support', hint: 'python', type: 'python', model: null },
          { name: 'coder', hint: '', type: 'claude-code', model: 'claude-sonnet-5-6' },
        ],
        catalog: { ok: true, value: [entry, qa, inContainers] },
        onReloadCatalog: () => {},
        choice: { agent: o.agent === undefined ? 'support' : o.agent, evalId: o.evalId },
        onChoice: () => {},
        draft: {
          tasks: 5,
          customers: {},
          graders: {},
          agentsOn: {},
          runsOn: o.runOn ? { [o.evalId]: o.runOn } : {},
          agentsChecked: {},
        },
        onDraft: () => {},
        results: [],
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

  it("doesn't wait for Claude Code or Codex for a run that needs neither", () => {
    // τ²-bench checks the work itself.
    expect(startEnabled(card({ evalId: 'tau2_retail', clis: [] }))).toBe(true);
  });

  const terminalBench = (runOn?: RunOn, more: { agent?: string; models?: Partial<Status> } = {}) =>
    card({ evalId: 'terminal_bench_4_1_cpu', clis: [], agent: 'coder', runOn, ...more });

  it('asks what an eval that could look adversarial runs on first, and only then says what a run takes', () => {
    const before = terminalBench();
    expect(text(before)).toContain('Some of its tasks are about security.');
    expect(text(before)).toContain('Choose what it runs on');
    expect(before).not.toContain('Use a separate key.');
    expect(startEnabled(before)).toBe(false);

    const html = terminalBench('api-key');
    const at = (said: string) => html.indexOf(said);
    expect(at('What it runs on')).toBeGreaterThan(-1);
    expect(at('Use a separate key.')).toBeGreaterThan(at('What it runs on'));
    expect(at('type="submit"')).toBeGreaterThan(at('Use a separate key.'));
    // It needs neither Claude Code on this computer, as each container has its own, nor a grader.
    expect(startEnabled(html)).toBe(true);
    expect(text(html)).toContain('on your Anthropic API key');
    expect(text(html)).not.toContain('Grader');
    // Beside the published scores, which are for another set of tasks.
    expect(text(html)).toContain('66 tasks, with three that need a GPU');
    // Folded, as nobody needs them to decide.
    expect(html).toMatch(/<details class="disclosure">.*One attempt at each task\./);
    expect(html).toMatch(/<details class="before-run-why">.*It goes on the command line\./);
    expect(card({ evalId: 'tau2_retail', clis: [] })).not.toContain('before-run');
  });

  it('holds Start for Terminal-Bench without an API key, on this computer, or with another kind of agent', () => {
    const keyless = terminalBench('api-key', { models: { agentKeyProblem: "It isn't set." } });
    expect(startEnabled(keyless)).toBe(false);
    expect(text(keyless)).toContain("It isn't set.");
    const here = terminalBench('local');
    expect(startEnabled(here)).toBe(false);
    expect(text(here)).toContain("Claude Code can't use a model on this computer.");
    expect(here).not.toContain('before-run');
    const python = terminalBench('api-key', { agent: 'support' });
    expect(startEnabled(python)).toBe(false);
    expect(text(python)).toContain('Only Claude Code agents can run this eval');
  });

  const notes = (tasks: TaskCount, found: Partial<ContainerCheck> | null) =>
    text(
      renderToStaticMarkup(
        createElement(BeforeRunNotes, {
          entry: { ...inContainers, tasks: 63 },
          tasks,
          check: found && {
            ok: true,
            value: {
              problems: [],
              fits: 34,
              cantRun: [{ task: 'big', place: 35, why: 'needs 16 CPUs, and Docker has 10' }],
              downloadGb: Array.from({ length: 63 }, (_, i) => i + 0.5),
              diskGb: Array.from({ length: 63 }, (_, i) => i + 40.5),
              atOnce: Array.from({ length: 63 }, (_, i) => (i < 34 ? 2 : 1)),
              freeGb: 50,
              hours: 8,
              emulated: { what: 'It is slower here.', why: 'The images are emulated.' },
              ...found,
            },
          },
          onAgain: () => {},
        }),
      ),
    );

  it('says how much a run of the chosen size downloads, how long a task can take, and that it is slower', () => {
    const shown = notes(5, {});
    expect(shown).toContain(
      'Up to about 4.5 GB to download the first time, and up to 8 hours for each task.',
    );
    expect(shown).toContain('It is slower here.');
    expect(shown).not.toContain('This computer can');
    expect(shown).not.toContain('Check again');
    expect(notes(34, {})).toContain('Up to about 34 GB');
    expect(notes(5, null)).toContain('Checking what this computer can run');
  });

  it('says when tasks of the chosen size run one at a time, and how long that can take', () => {
    expect(notes('all', {})).toContain(
      'Docker here has room for one task at a time, so 63 tasks can take very long: up to 504 hours.',
    );
    expect(notes(34, {})).not.toContain('one task at a time');
    expect(notes(1, { atOnce: [1] })).not.toContain('one task at a time');
  });

  it('warns of a disk that may be too small for a run of the chosen size, and lets it start', () => {
    const shown = notes(20, {});
    expect(shown).toContain(
      'The unpacked images and the running tasks can take an estimated 60 GB, and the disk that this repository is on has 50 GB free. Docker may keep them on another disk.',
    );
    expect(shown).not.toContain('Check again');
    expect(notes(5, {})).not.toContain('GB free');
  });

  it("says before Start that this computer can't run a task of the chosen size, and what it can", () => {
    const shown = notes('all', {});
    expect(shown).toContain('This computer can run 34 tasks at most, not 63:');
    expect(shown).toContain('big needs 16 CPUs, and Docker has 10.');
    expect(shown).toContain('Check again');
    const small = { task: 'a', place: 1, why: 'needs it' };
    const none = notes(2, { fits: 0, cantRun: [small, { ...small, task: 'b', place: 2 }] });
    expect(none).toContain("This computer can't run even the first task: a needs it.");
    expect(none).toContain('1 task more asks for too much as well.');
    const missing = notes(5, { problems: ["Docker isn't running."], fits: null, cantRun: [] });
    expect(missing).toContain("Docker isn't running.");
    expect(missing).not.toContain('This computer can');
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
          entry: null,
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
    expect(card(qa)).toContain("The grader isn't the one the published results used");
  });

  it('says nothing with the published grader, or for an eval that checks the work itself', () => {
    expect(card({ ...qa, grader: 'openai/gpt-4.1-2025-04-14' })).not.toContain("The grader isn't");
    expect(card(tau2)).not.toContain("The grader isn't");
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

  it('lists each task as a disclosure that opens to it, read when it first opens', () => {
    const html = renderToStaticMarkup(
      createElement(RunDetails, { result: withTasks(3), repo: '/repo' }),
    );
    expect(text(html)).toContain('Tasks');
    expect(html.match(/<details class="task-row">/g)).toHaveLength(3);
    expect(html.match(/<summary>/g)).toHaveLength(3);
    expect(text(html)).toContain('task-1 wrong');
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

  it("says what a container's tests said, with no expected answer to compare with", () => {
    const score = { value: t('0.0'), answer: null, explanation: t('1 failed', true) };
    const ran = {
      ...task,
      answer: t('Done.'),
      target: null,
      score: { ...score, graderReply: null },
      stepsRecorded: true,
    };
    const shown = text(
      renderToStaticMarkup(createElement(Transcript, { task: ran, inContainer: true })),
    );
    expect(shown).toContain('What its tests said 1 failed');
    expect(shown).toContain('The last 20,000 characters. The log has the rest.');
    expect(shown).toContain("Some of the agent's steps aren't shown here. The log has them.");
    expect(shown).not.toContain('Expected');
    expect(shown).not.toContain('Grader');
  });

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

  it('keeps the steps in a closed disclosure, with tool calls, results and errors', () => {
    const html = renderToStaticMarkup(createElement(Transcript, { task }));
    const steps = html.slice(html.indexOf('<details class="disclosure task-steps">'));
    expect(steps.startsWith('<details class="disclosure task-steps">')).toBe(true);
    expect(text(steps)).toContain('Steps (3 shown)');
    expect(text(steps)).toContain('Calls calculate {&quot;expression&quot;: &quot;1 + 1&quot;}');
    expect(text(steps)).toContain('Tool calculate');
    expect(text(steps)).toContain('Failed It timed out.');
    expect(text(steps)).toContain('The task had more messages than the app shows.');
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
    expect(text(html)).toContain("Past its limits, gg-eval didn't keep some of the agent's steps.");
    expect(text(html)).not.toContain('The log has them');
    expect(text(html)).not.toContain('shown here');
    const long = { ...task.steps[1], text: t('x'.repeat(20), true) } as TaskStep;
    const cut = renderToStaticMarkup(
      createElement(Transcript, { task: { ...task, steps: [long], stepsRecorded: true } }),
    );
    expect(text(cut)).toContain('Cut at 20,000 characters when it was kept.');
  });

  it('tells steps the log has but the app leaves out from those never kept', () => {
    const recorded = { ...task, stepsCut: true, stepsRecorded: true, stepsNotKept: false };
    const html = renderToStaticMarkup(createElement(Transcript, { task: recorded }));
    expect(text(html)).toContain("Some of the agent's steps aren't shown here. The log has them.");
    expect(text(html)).not.toContain("didn't keep");
  });

  it('shows a step whose text was cut, and says so, even if what is left is blank', () => {
    const blank = { ...task.steps[1], text: t(' '.repeat(20_000), true) } as TaskStep;
    const html = renderToStaticMarkup(
      createElement(Transcript, { task: { ...task, steps: [blank], stepsRecorded: true } }),
    );
    expect(html).toContain(' '.repeat(20_000));
    expect(text(html)).toContain('Cut at 20,000 characters when it was kept.');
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
      "Never in it: the questions, the agent's answers and steps",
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
