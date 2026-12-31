import { describe, expect, it, vi } from 'vitest';
import { checkedKey } from '../src/renderer/Composer';
import { STARTING } from '../src/renderer/progress';
import {
  agentSetUpOn,
  backFrom,
  canRunAgain,
  choiceInFolder,
  ended,
  howAgain,
  isShown,
  modelsForMore,
  NEW_DRAFT,
  ranIn,
  recentRuns,
  type SessionRun,
  shownAfter,
  shownFor,
} from '../src/renderer/recent';
import { NOT_TIMED } from '../src/renderer/time-left';
import { type CatalogEntry, DEFAULT_TASKS, RUN_HOW, type RunResult } from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
});

const result = (log: string, when: string): RunResult =>
  ({ log, when, evalId: 'simple', agent: 'research' }) as RunResult;

const session = (id: number, startedAt: string, outcome: SessionRun['outcome']): SessionRun => ({
  id,
  evalId: 'simple',
  agent: 'research',
  agentModel: null,
  tasks: 5,
  userModel: null,
  grader: null,
  how: RUN_HOW,
  repo: '/repo',
  startedAt: Date.parse(startedAt),
  finishedAt: null,
  outcome,
  progress: STARTING,
  tiles: [],
  timing: NOT_TIMED,
  expected: null,
});

describe('recentRuns', () => {
  const saved = [
    result('/b.eval', '2026-12-20T10:00:00Z'),
    result('/a.eval', '2026-12-18T10:00:00Z'),
  ];

  it('lists a run that finished here once, before and after the saved ones are read again', () => {
    const finished = session(1, '2026-12-20T10:00:00Z', {
      ok: true,
      value: result('/b.eval', '2026-12-20T10:00:00Z'),
    });
    for (const list of [saved, saved.slice(1)]) {
      const recent = recentRuns([finished], list);
      expect(recent.map((r) => r.result?.log)).toEqual(['/b.eval', '/a.eval']);
      expect(recent[0]?.open).toEqual({ id: 1 });
    }
  });

  it('puts the newest first and says how each ended', () => {
    const runs = [
      session(4, '2026-12-21T10:00:00Z', null),
      session(3, '2026-12-19T10:00:00Z', { ok: false, reason: 'cancelled', error: 'Stopped.' }),
      session(2, '2026-12-19T09:00:00Z', { ok: false, reason: 'engine', error: 'x' }),
    ];
    expect(recentRuns(runs, saved).map((r) => r.state)).toEqual([
      'running',
      'done',
      'stopped',
      'failed',
      'done',
    ]);
  });

  it('knows which one is shown', () => {
    const [running, newest] = recentRuns([session(4, '2026-12-21T10:00:00Z', null)], saved);
    if (!running || !newest) throw new Error('two runs expected');
    expect(isShown(running, { id: 4 })).toBe(true);
    expect(isShown(newest, { log: '/b.eval' })).toBe(true);
    expect(isShown(newest, { id: 4 })).toBe(false);
    expect(isShown(running, null)).toBe(false);
  });
});

describe('a run that the person said no to', () => {
  const no = { ok: false, reason: 'declined', error: 'Nothing was run.' } as const;
  const old = session(1, '2026-12-19T10:00:00Z', { ok: false, reason: 'engine', error: 'x' });
  const asked = session(2, '2026-12-20T10:00:00Z', null);

  it('is nowhere after it, and one that was stopped still is', () => {
    expect(ended([asked, old], 2, no, 0)).toEqual([old]);
    const stopped = { ok: false, reason: 'cancelled', error: 'Stopped.' } as const;
    expect(recentRuns(ended([asked, old], 2, stopped, 7), []).map((r) => r.state)).toEqual([
      'stopped',
      'failed',
    ]);
    expect(ended([asked], 2, stopped, 7)[0]?.finishedAt).toBe(7);
  });

  it("doesn't count as one that ran here, not even while they are asked", () => {
    expect(ranIn([asked], '/repo')).toBe(false);
    expect(ranIn(ended([asked], 2, no, 0), '/repo')).toBe(false);
    const going = { ...asked, progress: { ...STARTING, tasks: 5 } };
    expect(ranIn([going], '/repo')).toBe(true);
    expect(ranIn([going], '/other')).toBe(false);
    expect(ranIn([old], '/repo')).toBe(true);
  });

  it('leaves the person where they started it, unless they went elsewhere meanwhile', () => {
    const its = { id: 2 };
    const composer = { section: 'run', shown: null } as const;
    const again = { section: 'run', shown: { id: 1 } } as const;
    const results = { section: 'results', shown: { log: '/a.eval' } } as const;
    for (const before of [composer, again, results])
      expect(backFrom({ section: 'run', shown: its }, 2, before)).toEqual(before);
    expect(backFrom({ section: 'evals', shown: its }, 2, again)).toEqual({
      section: 'evals',
      shown: { id: 1 },
    });
    for (const now of [again, composer]) expect(backFrom(now, 2, results)).toBe(now);
  });
});

describe('running a shown run again', () => {
  const retail = {
    id: 'retail',
    kind: 'tools',
    cantRun: null,
    publishedUserModel: 'openai/gpt-4.1',
    couldLookAdversarial: null,
  } as CatalogEntry;
  const ok = {
    entry: retail,
    userModel: 'openai/gpt-4.1',
    here: true,
    sameAgent: true,
    running: false,
    clis: null,
    agentType: 'python',
    tasks: 5,
    grader: null,
    how: RUN_HOW,
  };

  it('can when nothing is in the way', () => {
    expect(canRunAgain(ok)).toBe(true);
  });

  it("can't when the catalog says the eval can't run now", () => {
    expect(canRunAgain({ ...ok, entry: { ...retail, cantRun: 'Unavailable' } })).toBe(false);
    expect(canRunAgain({ ...ok, entry: null })).toBe(false);
  });

  it("can't with a customer model the engine would refuse", () => {
    expect(canRunAgain({ ...ok, userModel: 'claude-code/sonnet' })).toBe(true);
    const tools = { ...retail, customerHasTools: true };
    expect(canRunAgain({ ...ok, entry: tools, userModel: 'claude-code/sonnet' })).toBe(false);
    expect(canRunAgain({ ...ok, userModel: 'codex/gpt-6.1-terra' })).toBe(false);
    expect(canRunAgain({ ...ok, userModel: null })).toBe(false);
  });

  it("can't when Claude Code or Codex, as they are now, can't do what they did", () => {
    const one = (signedIn: boolean) => ({ found: true, version: null, signedIn, billing: null });
    const signedOut = { claude: one(false), codex: one(true) };
    const byClaude = { ...ok, userModel: 'claude-code/claude-sonnet-5-5' };
    expect(canRunAgain({ ...byClaude, clis: signedOut })).toBe(false);
    expect(canRunAgain({ ...byClaude, clis: { ...signedOut, claude: one(true) } })).toBe(true);
    expect(canRunAgain({ ...ok, clis: signedOut })).toBe(true);
    const qa = { ...retail, kind: 'question', publishedUserModel: null };
    const graded = { ...ok, entry: qa, userModel: null, clis: signedOut };
    expect(canRunAgain({ ...graded, grader: 'claude-code/sonnet' })).toBe(false);
    expect(canRunAgain({ ...graded, grader: 'codex/gpt-6.1-terra' })).toBe(true);
  });

  it("can't with a grader the engine would refuse", () => {
    const qa = { ...ok, entry: { ...retail, publishedUserModel: null }, userModel: null };
    expect(canRunAgain({ ...qa, grader: 'openai/gpt-4.1-2025-04-14' })).toBe(true);
    expect(canRunAgain({ ...qa, grader: 'gg-agent/research' })).toBe(false);
  });
});

describe('running an eval that could look adversarial again', () => {
  const entry = {
    id: 'pretend',
    kind: 'question',
    cantRun: null,
    publishedUserModel: null,
    couldLookAdversarial: 'It has instructions planted in web pages.',
  } as CatalogEntry;
  const ok = {
    entry,
    userModel: null,
    here: true,
    sameAgent: true,
    running: false,
    clis: null,
    agentType: 'python',
    tasks: 5,
    grader: 'openai/gpt-4.1',
    how: { agentOn: null, runOn: 'api-key' as const, agentChecked: true },
  };

  it('needs all that the first run did', () => {
    expect(canRunAgain(ok)).toBe(true);
    expect(canRunAgain({ ...ok, how: { ...ok.how, runOn: null } })).toBe(false);
    expect(canRunAgain({ ...ok, how: { ...ok.how, agentChecked: false } })).toBe(false);
    expect(
      canRunAgain({ ...ok, how: { ...ok.how, agentChecked: false, agentOn: 'api-key' } }),
    ).toBe(true);
    expect(canRunAgain({ ...ok, grader: null })).toBe(false);
  });
});

describe('running again', () => {
  it('keeps what was confirmed only for the agent that it was about', () => {
    const how = { agentOn: null, runOn: 'api-key' as const, agentChecked: true };
    const run = { ...session(1, '2026-12-29', null), agentId: 'a', how };
    expect(howAgain(run, [{ name: 'research', id: 'a' }])).toEqual(how);
    const not = { ...how, agentChecked: false };
    // Another agent under the name, the same one under another name, and one whose id isn't known.
    expect(howAgain(run, [{ name: 'research', id: 'b' }])).toEqual(not);
    expect(howAgain(run, [{ name: 'other', id: 'a' }])).toEqual(not);
    expect(howAgain({ ...run, agentId: null }, [{ name: 'research', id: null }])).toEqual(not);
  });
});

describe('opening another folder', () => {
  const choice = { agent: 'support', evalId: 'retail' };
  const draft = {
    tasks: 'all' as const,
    customers: { retail: 'anthropic/custom' },
    graders: {},
    agentsOn: {},
    agentModels: {},
    runsOn: {},
    agentsChecked: {},
  };

  it('starts the composer afresh', () => {
    expect(choiceInFolder('/a', '/b', choice, draft, false)).toEqual({
      choice: { agent: null, evalId: null },
      draft: {
        tasks: DEFAULT_TASKS,
        customers: {},
        graders: {},
        agentsOn: {},
        agentModels: {},
        runsOn: {},
        agentsChecked: {},
      },
    });
  });

  it('keeps what was chosen when the same folder is opened again', () => {
    expect(choiceInFolder('/a', '/a', choice, draft, false)).toEqual({ choice, draft });
  });

  it('keeps the eval, and what was chosen for it alone, on the way to a first run', () => {
    const graders = { retail: 'openai/custom', other: 'openai/other' };
    const kept = {
      choice: { agent: null, evalId: 'retail' },
      draft: { ...NEW_DRAFT, tasks: 'all', graders: { retail: 'openai/custom' } },
    };
    const now = { ...draft, graders };
    expect(choiceInFolder(null, '/b', choice, now, true)).toEqual(kept);
    expect(choiceInFolder('/a', '/b', choice, now, true)).toEqual(kept);
    const without = { choice: { agent: null, evalId: null }, draft: NEW_DRAFT };
    expect(choiceInFolder('/a', '/b', { ...choice, evalId: null }, now, true)).toEqual(without);
  });

  it('never takes what was confirmed or chosen of an agent to another folder, nor back', () => {
    // An agent there can have the same name and id, as an id doesn't tell the folder.
    const agent = { name: 'support', id: 'same' };
    for (const on of ['api-key', 'local'] as const) {
      const confirmed = {
        ...draft,
        agentsOn: { support: 'api-key' as const },
        agentModels: { support: 'claude-opus-5-5' },
        runsOn: { retail: on },
        agentsChecked: { [checkedKey('/a', agent, on)]: true },
      };
      for (const first of [true, false]) {
        const b = choiceInFolder('/a', '/b', choice, confirmed, first);
        const back = choiceInFolder('/b', '/a', b.choice, b.draft, first);
        for (const { draft: there } of [b, back]) {
          expect(there.agentsChecked).toEqual({});
          expect(there.runsOn).toEqual({});
          expect(there.agentsOn).toEqual({});
          expect(there.agentModels).toEqual({});
        }
      }
    }
  });
});

describe('going to a section', () => {
  it('shows the composer on Run, or the run still going if the composer was up', () => {
    const going = session(2, '2026-12-20T10:00:00Z', null);
    expect(shownAfter('run', { id: 1 }, null)).toBeNull();
    expect(shownAfter('run', null, going)).toEqual({ id: 2 });
    expect(shownAfter('run', { id: 2 }, going)).toBeNull();
    expect(shownAfter('evals', { id: 1 }, null)).toEqual({ id: 1 });
  });
});

describe('opening a saved run', () => {
  it('opens the run of this session it came from, which knows how many tasks ended', () => {
    const here = session(3, '2026-12-20T10:00:00Z', {
      ok: true,
      value: result('/c.eval', '2026-12-20T10:00:00Z'),
    });
    expect(shownFor('/c.eval', [here])).toEqual({ id: 3 });
    expect(shownFor('/d.eval', [here])).toEqual({ log: '/d.eval' });
  });
});

describe('agentSetUpOn', () => {
  const how = { agentOn: null, runOn: null, agentChecked: false };

  it('is what the run starts a Claude Code agent with, and null for one that chooses in its code', () => {
    const open = { type: 'claude-code', model: null };
    expect(agentSetUpOn({ ...open, model: 'claude-opus-5-6' }, how)).toBe('claude-opus-5-6');
    expect(agentSetUpOn(open, { ...how, agentModel: 'opus' })).toBe('opus');
    expect(agentSetUpOn(open, how)).toBe('sonnet');
    expect(agentSetUpOn({ type: 'langgraph', model: null }, how)).toBeNull();
    expect(agentSetUpOn(null, how)).toBeNull();
  });
});

describe('modelsForMore', () => {
  const agent = { name: 'open', type: 'claude-code', model: null };
  const chosen = { open: 'opus', other: 'haiku' };

  it('has the model that the run was really on, and not one chosen since', () => {
    expect(modelsForMore(chosen, agent, 'claude-sonnet-5-7')).toEqual({
      open: 'claude-sonnet-5-7',
      other: 'haiku',
    });
    expect(modelsForMore({}, agent, 'claude-sonnet-5-7')).toEqual({ open: 'claude-sonnet-5-7' });
    // It ran on the engine's own choice, which is what no choice gets.
    expect(modelsForMore(chosen, agent, null)).toEqual({ other: 'haiku' });
  });

  it('has the other model that an agent with one in its code was put on, or its own', () => {
    const python = { ...agent, type: 'python' };
    expect(modelsForMore({}, python, 'openai/gpt-4.1')).toEqual({ open: 'openai/gpt-4.1' });
    expect(modelsForMore({ open: 'openai/gpt-4.1' }, python, null)).toEqual({});
  });

  it('leaves alone those of an agent that names its model', () => {
    expect(modelsForMore(chosen, { ...agent, model: 'opus' }, 'claude-opus-5-6')).toBe(chosen);
    expect(modelsForMore(chosen, null, 'claude-opus-5-6')).toBe(chosen);
  });
});
