import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { agentGroups, inView, whatIs } from '../src/renderer/agent-groups';
import type { FindReason } from '../src/renderer/finding';
import type { FindResult, FoundAgent } from '../src/shared/api';

const agent = (file: string, over: Partial<FoundAgent> = {}): FoundAgent => ({
  name: file,
  type: 'langgraph',
  about: `Deep Agents, agent in ${file}`,
  model: null,
  file,
  example: false,
  worktree: null,
  ...over,
});
const example = (file: string) => agent(file, { example: true });
const copy = (file: string) => agent(file, { worktree: { folder: 'shop-fix', of: 'shop' } });
const claude = agent('CLAUDE.md', { type: 'claude-code', about: 'Claude Code, on m' });
const MANY = [
  example('playground/x/agent.py'),
  copy('shop-fix/bots/refunds.py'),
  agent('shop/bots/refunds.py'),
  agent('shop/agent.py'),
  agent('research/agent.py'),
  claude,
];

describe('agentGroups', () => {
  it('puts agents under their folders, and what is likely not meant last and closed', () => {
    const groups = agentGroups(MANY, 'work');
    expect(groups.map((g) => [g.title, g.agents.length, g.closed])).toEqual([
      ['shop', 2, false],
      ['research', 1, false],
      ['Claude Code', 1, false],
      ['Tests and examples', 1, true],
      ['shop-fix', 1, true],
    ]);
    expect(groups.at(-1)?.note).toContain('A git worktree of shop');
    // None is left out.
    expect(groups.flatMap((g) => g.agents)).toHaveLength(MANY.length);
  });

  it('parts the folders where they differ, and names none when there is one', () => {
    const under = ['src/bots/a/x.py', 'src/bots/a/z.py', 'src/bots/b/x.py', 'src/bots/y.py'].map(
      (f) => agent(f),
    );
    expect(agentGroups(under, 'work').map((g) => g.title)).toEqual([
      'src/bots/a',
      'src/bots/b',
      'src/bots',
    ]);
    const atTop = ['a.py', 'bots/b.py', 'bots/c.py'].map((f) => agent(f));
    expect(agentGroups(atTop, 'work').map((g) => g.title)).toEqual(['work', 'bots']);
    // A name over each one alone says no more than its file.
    const alone = [agent('a.py'), agent('bots/b.py')];
    expect(agentGroups(alone, 'work').map((g) => g.title)).toEqual([null]);
    const one = agentGroups([agent('bots/a.py'), agent('bots/b.py'), claude], 'work');
    expect(one.map((g) => [g.title, g.agents.length])).toEqual([[null, 3]]);
  });

  it('keeps the names of the folders as agents are saved', () => {
    const left = [agent('shop/a.py'), agent('research/a.py')];
    const among = [...left, agent('shop/saved.py')];
    expect(agentGroups(left, 'work', among).map((g) => g.title)).toEqual(['shop', 'research']);
  });

  it('opens the examples when there is nothing else', () => {
    expect(agentGroups([example('examples/a.py')], 'work').map((g) => g.closed)).toEqual([false]);
  });

  it('saves all that are in view, and the closed ones only once opened', () => {
    const groups = agentGroups(MANY, 'work');
    expect(inView(groups, {})).toHaveLength(4);
    expect(inView(groups, { examples: true }).map((a) => a.file)).toContain(
      'playground/x/agent.py',
    );
  });

  it('says the file once', () => {
    expect(whatIs(agent('a.py'), false)).toBe('Deep Agents, agent');
    expect(whatIs(agent('a.py', { about: 'It is in a.py' }), true)).toBe('It is in a.py');
  });
});

describe('the lists of agents', () => {
  let AgentSetup: typeof import('../src/renderer/AgentSetup').AgentSetup;
  let views: typeof import('../src/renderer/AgentsView');
  let FolderList: typeof import('../src/renderer/FolderMenu').FolderList;
  beforeAll(async () => {
    (globalThis as { window?: unknown }).window = { ggEval: {} };
    ({ AgentSetup } = await import('../src/renderer/AgentSetup'));
    views = await import('../src/renderer/AgentsView');
    ({ FolderList } = await import('../src/renderer/FolderMenu'));
  });

  const nothing = () => {};
  const none = () => Promise.resolve(null);
  const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
  const value: FindResult = {
    listed: [agent('saved.py', { about: null })],
    found: MANY,
    outOfReach: [],
    problems: [],
    skipped: [],
    help: null,
  };
  const shared = { repo: '/x/work', onChoose: nothing, onFindAgain: nothing, onAdd: none };
  const agents = (finding: FindReason | null, found: FindResult | null = value) =>
    renderToStaticMarkup(
      createElement(views.AgentsView, {
        ...shared,
        found: found && { ok: true, value: found },
        finding,
        results: [],
        resultsFailed: null,
        catalog: [],
        open: null,
        onOpen: nothing,
        onRemove: none,
        onSuggest: nothing,
        onRun: nothing,
        onOpenPair: nothing,
      }),
    );
  const setup = (finding: FindReason | null, found: FindResult | null = value) =>
    renderToStaticMarkup(
      createElement(AgentSetup, {
        ...shared,
        starting: false,
        recent: [],
        found: found && { ok: true, value: found },
        finding,
        onOpen: nothing,
        onAgents: nothing,
      }),
    );

  it('keep the likely tests closed, and out of what is saved at once', () => {
    for (const html of [agents(null), setup(null)]) {
      expect(html.match(/<details class="agent-folder">/g)).toHaveLength(2);
      expect(text(html)).toContain('Save all 4');
      expect(html).toContain('title="playground/x/agent.py"');
      expect(text(html)).toContain(
        'Not an agent in your code: Claude Code itself, with this repository&#x27;s CLAUDE.md.',
      );
    }
  });

  it('stay on the screen while they are updated, which is said as it is', () => {
    for (const show of [agents, setup]) {
      const saved = text(show('saved'));
      expect(saved).toContain('Saved to gg-eval.yaml. Updating the list…');
      expect(show('saved')).toContain('title="research/agent.py"');
      expect(saved).not.toContain('Looking');
      expect(text(show('again'))).toContain('Looking through the repository again…');
      expect(text(show('open', null))).toMatch(/Looking (through|for)/);
    }
    // Nothing was found, so there is no list to keep, and a proposal was just saved.
    expect(text(setup('saved', { ...value, found: [] }))).toContain('Saved to gg-eval.yaml.');
  });

  it('offer to remove a saved one, and say what stays', () => {
    expect(agents(null)).toContain('aria-label="Remove saved.py from gg-eval.yaml"');
    const asks = createElement(views.RemoveAgent, {
      repo: '/x/work',
      name: 'support',
      onRemove: none,
      onKeep: nothing,
    });
    expect(text(renderToStaticMarkup(asks))).toContain('Its code and its results stay');
  });

  it('let a folder be removed from the list, or closed, and say what stays', () => {
    const html = (repo: string | null) =>
      renderToStaticMarkup(
        createElement(FolderList, {
          repo,
          recent: ['/x/work', '/x/other'],
          onPick: nothing,
          onChoose: nothing,
          onForget: vi.fn(),
          onClose: nothing,
          close: nothing,
        }),
      );
    expect(html('/x/work')).toContain('aria-label="Remove other from this list"');
    expect(html('/x/work')).toContain('aria-label="Remove work from this list"');
    expect(text(html('/x/work'))).toContain('Its files and saved results stay in the folder.');
    expect(text(html('/x/work'))).toContain('Close work and start again');
    expect(text(html(null))).not.toContain('start again');
  });
});
