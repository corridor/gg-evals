import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { agentGroups, foundText, toSaveAll, whatIs } from '../src/renderer/agent-groups';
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
      ['Tests, examples and old code', 1, true],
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
    const files = ['shop/bots/refunds.py', 'shop/agent.py', 'research/agent.py'];
    // Claude Code is in view, but isn't an agent in the code.
    expect(toSaveAll(groups, {}).map((a) => a.file)).toEqual(files);
    expect(toSaveAll(groups, { examples: true }).map((a) => a.file)).toEqual([
      ...files,
      'playground/x/agent.py',
    ]);
  });

  it('saves those that can no longer be closed, though they were once', () => {
    const closed = { examples: false };
    const examples = [example('examples/a.py'), example('examples/b.py')];
    expect(toSaveAll(agentGroups([agent('a.py'), ...examples], 'work'), closed)).toHaveLength(1);
    // The last other agent was saved, so they are all there is to show.
    expect(toSaveAll(agentGroups(examples, 'work'), closed)).toHaveLength(2);
  });

  it('says how many there are of each kind, when there is more than one', () => {
    expect(foundText(MANY)).toBe(
      '6 more found: 3 in your code, Claude Code and 2 in tests, examples, old code or worktrees',
    );
    expect(foundText([agent('a.py'), copy('b/a.py')])).toBe(
      '2 more found: 1 in your code and 1 in worktrees',
    );
    expect(foundText([agent('a.py'), example('b/a.py')])).toBe(
      '2 more found: 1 in your code and 1 in tests, examples or old code',
    );
    expect(foundText([agent('a.py'), agent('b.py')])).toBe('2 more found');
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
      expect(text(html)).toContain('Save all 3');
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

  it('save nothing from before a removal, when a name can still mean another agent', () => {
    for (const show of [agents, setup]) {
      const saves = (finding: FindReason | null) =>
        show(finding)
          // The form for another agent saves what the person typed, and nothing of the list.
          .replace(/<legend[^>]*>How gg-eval reaches it.*?>Save</s, '')
          .split('<button')
          .filter((b) => /Save( all 3)?</.test(b));
      expect(saves('removed').length).toBeGreaterThan(1);
      expect(saves('removed').every((b) => b.includes('disabled=""'))).toBe(true);
      expect(saves('again').some((b) => b.includes('disabled=""'))).toBe(false);
    }
  });

  it('offer to remove a saved one, and say what stays and what is lost', () => {
    expect(agents(null)).toContain('aria-label="Remove saved.py from gg-eval.yaml"');
    const asks = (byHand: string[] | null) =>
      text(
        renderToStaticMarkup(
          createElement(views.RemoveAgent, {
            repo: '/x/work',
            name: 'support',
            byHand,
            onRemove: none,
            onKeep: nothing,
          }),
        ),
      );
    expect(asks([])).toContain('Its code and its results stay. You can save it again.');
    expect(asks([])).not.toContain('Open gg-eval.yaml');
    const lost = asks(['about', 'with_tools']);
    expect(lost).toContain('but what its lines say for about and with_tools is lost.');
    expect(asks(null)).toContain('doesn&#x27;t find this one by itself');
    expect(asks(null)).not.toContain('You can save it again');
    // To copy the lines first.
    for (const html of [lost, asks(null)]) expect(html).toContain('Open gg-eval.yaml');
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
