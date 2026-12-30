import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';
import type { AddHelpState } from '../src/renderer/proposal';
import type { FindResult, Proposal, Status } from '../src/shared/api';

// The page's modules reach for the preload's API when they load.
let AgentSetup: typeof import('../src/renderer/AgentSetup').AgentSetup;
let AgentsView: typeof import('../src/renderer/AgentsView').AgentsView;
let AddHelpContext: typeof import('../src/renderer/proposal').AddHelpContext;
let fieldsFor: typeof import('../src/renderer/OtherAgentForm').fieldsFor;
let afterFinding: typeof import('../src/renderer/proposal').afterFinding;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ AgentSetup } = await import('../src/renderer/AgentSetup'));
  ({ AgentsView } = await import('../src/renderer/AgentsView'));
  ({ fieldsFor } = await import('../src/renderer/OtherAgentForm'));
  ({ AddHelpContext, afterFinding } = await import('../src/renderer/proposal'));
});

const none: FindResult = {
  listed: [],
  found: [],
  outOfReach: [],
  problems: [],
  skipped: [],
  help: { prompt: 'Find it.', example: 'agents:\n  - name: mine\n' },
};
const some = { ...none, found: [{ name: 'other', type: 'langgraph', about: null, model: null }] };

const status = (
  claude: boolean,
  codex: boolean,
  signedIn = true,
  billing: Status['clis']['claude']['billing'] = 'plan',
): AddHelpState['status'] => {
  const one = (found: boolean): Status['clis']['claude'] => ({
    found,
    version: null,
    signedIn,
    billing,
  });
  const clis = { claude: one(claude), codex: one(codex) };
  return { ok: true, value: { version: '1', clis, agentKeyProblem: null, keys: [], local: [] } };
};

const nothing = () => {};
const both = (state: Partial<AddHelpState>, result = none) => {
  const value: AddHelpState = {
    status: status(true, true),
    looked: { at: 'idle' },
    saveError: null,
    onLook: nothing,
    onCancel: nothing,
    onDismiss: nothing,
    onSave: nothing,
    onAdded: nothing,
    ...state,
  };
  const found = { ok: true, value: result } as const;
  const shared = { repo: '/x/kiku', found, finding: null, onChoose: nothing };
  const screens = [
    createElement(AgentSetup, {
      ...shared,
      starting: false,
      recent: [],
      onOpen: nothing,
      onFindAgain: nothing,
      onAdd: async () => null,
      onAgents: nothing,
    }),
    createElement(AgentsView, {
      ...shared,
      results: [],
      resultsFailed: null,
      catalog: [],
      open: null,
      onOpen: nothing,
      onFindAgain: nothing,
      onAdd: async () => null,
      onRemove: () => Promise.resolve(null),
      onSuggest: nothing,
      onRun: nothing,
      onOpenPair: nothing,
    }),
  ];
  return screens.map((screen) =>
    renderToStaticMarkup(createElement(AddHelpContext, { value }, screen))
      .replace(/<[^>]+>/g, ' ')
      .replace(/&#x27;/g, "'")
      .replace(/&quot;/g, '"')
      .replace(/\s+/g, ' '),
  );
};

const proposal: Proposal = {
  id: 'ab'.repeat(32),
  reason: 'Bot answers customers.',
  agents: [{ name: 'support', type: 'python', about: null, model: null }],
  addition: 'agents:\n  - name: support\n',
  file: { path: 'gg_eval_agent.py', text: 'def answer(question): ...\n' },
  leftOut: false,
};

describe('where no agent was found', () => {
  it('says what one is, that there may be none, and the ways to add one', () => {
    for (const shown of both({})) {
      expect(shown).toContain('No agents found in kiku');
      expect(shown).toContain('a project with no agent in it has nothing to evaluate');
      expect(shown).toContain('Have Claude Code find it');
      expect(shown).toContain(
        'Uses your Claude plan. Sends code from kiku, with any key written in it, to your Claude Code, on the newest Sonnet.',
      );
      expect(shown).toContain('Copy prompt');
      expect(shown).toContain('agents: - name: mine');
      expect(shown).toContain('Everything gg-eval.yaml can say');
      expect(shown).toContain('Use a command or web address');
      expect(shown).toMatch(/Command .*without a shell.*Name .*Folder it runs in .*Save/);
    }
  });

  it("offers Claude Code only where it can be used, and says why Codex isn't", () => {
    for (const shown of both({ status: status(false, true) })) {
      expect(shown).not.toContain('Have Claude Code');
      expect(shown).toContain("Codex can't be limited to reading files");
      expect(shown).toContain('Copy prompt');
    }
    for (const shown of both({ status: status(true, false, false) }))
      expect(shown).not.toContain('Have Claude Code');
    // Not held back while it isn't known.
    for (const shown of both({ status: null })) expect(shown).toContain('Have Claude Code find it');
  });

  it('says that it costs money where Claude Code is on a key, or may be', () => {
    for (const shown of both({ status: status(true, true, true, 'api_key') })) {
      expect(shown).toContain(
        'Uses the API key that Claude Code is signed in with, which costs money.',
      );
      expect(shown).not.toContain('plan');
    }
    for (const unknown of [null, status(true, true, true, null)])
      for (const shown of both({ status: unknown }))
        expect(shown).toContain(
          'Uses your Claude plan, if that is how it is signed in. An API key costs money.',
        );
  });

  it('can be stopped while Claude Code looks', () => {
    for (const shown of both({ looked: { at: 'looking' } })) {
      expect(shown).toContain('Claude Code is looking through kiku');
      expect(shown).toContain('Cancel');
    }
  });

  it('shows all of a proposal, and that nothing is saved yet', () => {
    for (const shown of both({
      looked: { at: 'done', outcome: { ok: true, value: proposal } },
    })) {
      expect(shown).toContain('Claude Code found an agent');
      expect(shown).toContain('Bot answers customers.');
      expect(shown).toContain('agents: - name: support');
      expect(shown).toContain('gg_eval_agent.py');
      expect(shown).toContain('def answer(question): ...');
      expect(shown).toContain('Nothing is saved yet.');
      expect(shown).toMatch(/Save it .*Don't save/);
    }
  });

  it('takes no agent for an answer, not a failure', () => {
    const value = { ...proposal, id: null, agents: [], file: null, reason: "It's a Swift app." };
    for (const shown of both({ looked: { at: 'done', outcome: { ok: true, value } } })) {
      expect(shown).toContain('Claude Code found no agent in kiku');
      expect(shown).toContain("It's a Swift app. That leaves nothing here to evaluate.");
      expect(shown).not.toContain('Save it');
    }
  });

  it('says what went wrong, and offers to look again', () => {
    const outcome = { ok: false, reason: 'engine', error: 'The limit is used up.' } as const;
    for (const shown of both({ looked: { at: 'done', outcome } })) {
      expect(shown).toContain('The limit is used up.');
      expect(shown).toContain('Ask Claude Code again');
      expect(shown).toContain('Dismiss');
    }
  });
});

it('says which file Claude Code has open', () => {
  const progress = { file: 'shop/bot.py', opened: 2 };
  for (const shown of both({ looked: { at: 'looking', progress } }))
    expect(shown).toContain('2 files opened, now shop/bot.py');
});

describe('where gg-eval is sure of none that it found', () => {
  const doubt = 'It may stop to ask a person.';
  const agents = some.found.map((a) => ({ ...a, sure: false, why: doubt }));
  const unsure = { ...none, found: agents };

  it('offers Claude Code first, unfolded, and says why of each', () => {
    for (const shown of both({}, unsure)) {
      expect(shown).toContain("gg-eval isn't sure which agent is yours in kiku");
      expect(shown.indexOf('Have Claude Code find it')).toBeLessThan(shown.indexOf(doubt));
      expect(shown).toContain('Uses your Claude plan.');
      expect(shown).toContain(doubt);
      expect(shown).not.toContain('Is your agent missing?');
    }
  });

  it('keeps the groups in view, with no reason where the name of the group is one', () => {
    const [a] = agents;
    const example = { ...a, name: 'demo', file: 'examples/demo.py', example: true, why: null };
    const claude = { ...a, name: 'cc', type: 'claude-code', file: 'CLAUDE.md', why: 'Not said.' };
    const found = [...agents, example, claude] as FindResult['found'];
    for (const shown of both({}, { ...none, found })) {
      expect(shown).toContain("gg-eval isn't sure which agent is yours in kiku");
      expect(shown).toMatch(/Tests, examples and old code 1 .* demo /);
      expect(shown.split(doubt)).toHaveLength(2);
      expect(shown).toContain('Not an agent in your code: Claude Code itself');
      expect(shown).not.toContain('Not said.');
    }
    const only = { ...none, found: [example] as FindResult['found'] };
    for (const shown of both({}, only)) expect(shown).toContain('Have Claude Code find it');
  });

  it('keeps it folded away once one is sure or saved', () => {
    const sure = {
      ...none,
      found: [...agents, { ...agents[0], name: 'b', sure: true, why: null }],
    };
    const saved = { ...unsure, listed: [{ ...some.found[0], name: 'c' }] };
    for (const result of [sure, saved] as FindResult[])
      for (const shown of both({}, result)) {
        expect(shown).not.toContain("isn't sure which agent is yours");
        expect(shown).toContain('Is your agent missing?');
        expect(shown).toContain(doubt);
      }
  });
});

describe('looking for the agents again', () => {
  const failed = { ok: false, reason: 'engine', error: 'No.' } as const;
  it('puts away what a look gave, but a proposal that can still be saved', () => {
    const none = { ...proposal, id: null, agents: [] };
    expect(afterFinding({ at: 'done', outcome: failed })).toEqual({ at: 'idle' });
    expect(afterFinding({ at: 'done', outcome: { ok: true, value: none } })).toEqual({
      at: 'idle',
    });
    for (const kept of [
      { at: 'done', outcome: { ok: true, value: proposal } },
      { at: 'looking' },
      { at: 'saving', outcome: { ok: true, value: proposal } },
    ] as const)
      expect(afterFinding(kept)).toBe(kept);
  });
});

describe("where the person's agent may not be among those found", () => {
  it('has the same help, folded away', () => {
    for (const shown of both({}, some)) {
      expect(shown).toContain('Is your agent missing?');
      expect(shown).toContain('Copy prompt');
      expect(shown).not.toContain('No agents found');
    }
    for (const shown of both({ looked: { at: 'looking' } }, some)) {
      expect(shown).not.toContain('Is your agent missing?');
      expect(shown).toContain('Claude Code is looking through kiku');
    }
  });

  it("doesn't say that there is nothing to evaluate when no other is found", () => {
    const value = { ...proposal, id: null, agents: [], file: null, reason: 'All is there.' };
    for (const result of [some, { ...none, listed: some.found }])
      for (const shown of both({ looked: { at: 'done', outcome: { ok: true, value } } }, result)) {
        expect(shown).toContain('Claude Code found no other agent in kiku All is there.');
        expect(shown).not.toContain('nothing here to evaluate');
        expect(shown).not.toContain('Choose another folder');
      }
  });
});

it('keeps nothing that was typed for a command in the fields of a web address', () => {
  const [command, http] = (['command', 'http'] as const).map(
    (kind) => fieldsFor(kind, '/x/kiku', 'chat', nothing).key,
  );
  // React keeps an input, and what is in it, where the element in its place has the same type and key.
  expect(command).not.toBe(http);
});
