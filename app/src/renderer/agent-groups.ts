import type { FoundAgent } from '../shared/api';
import { listOf } from './format';
import { frameworkName } from './history';

export interface AgentGroup {
  key: string;
  /** Null when there is nothing to tell it apart from. */
  title: string | null;
  note: string | null;
  /** Whether it is closed until the person opens it. */
  closed: boolean;
  agents: FoundAgent[];
}

const foldersOf = (a: FoundAgent): string[] => a.file?.split('/').slice(0, -1) ?? [];

function byFolder(agents: FoundAgent[], folderOf: (a: FoundAgent) => string) {
  const folders = new Map<string, FoundAgent[]>();
  for (const a of agents) {
    const folder = folderOf(a);
    folders.set(folder, [...(folders.get(folder) ?? []), a]);
  }
  return folders;
}

/** How many of their first folders all the agents share. */
function sharedDepth(paths: string[][]): number {
  const [first = []] = paths;
  let depth = 0;
  while (depth < first.length && paths.every((p) => p[depth] === first[depth])) depth += 1;
  return depth;
}

/**
 * The agents by the folder they are in, from where their folders part. Tests, examples and old code, and other checkouts of a
 * repository, come last in groups of their own, closed when there is anything else to show. `top` names the repository. `among` has the
 * agents that aren't listed here too, so that the names don't come and go as agents are saved.
 */
export function agentGroups(
  agents: FoundAgent[],
  top: string,
  among: FoundAgent[] = agents,
): AgentGroup[] {
  const own = agents.filter((a) => !a.worktree && !a.example);
  const inCode = (a: FoundAgent) => a.type !== 'claude-code' && !a.worktree && !a.example;
  const claude = own.filter((a) => !inCode(a));
  const code = own.filter(inCode);
  const everyCode = among.filter(inCode);
  const depth = sharedDepth(everyCode.map(foldersOf));
  const folderOf = (a: FoundAgent) =>
    foldersOf(a)
      .slice(0, depth + 1)
      .join('/');
  const folders = byFolder(code, folderOf);
  const everyFolder = byFolder(everyCode, folderOf);
  // A name over each agent alone says no more than its file does.
  const titled = everyFolder.size > 1 && everyFolder.size < everyCode.length;
  const groups: AgentGroup[] = titled
    ? [...folders].map(([folder, list]) => ({
        key: `in ${folder}`,
        title: folder || top,
        note: null,
        closed: false,
        agents: list,
      }))
    : [];
  const rest = titled ? claude : own;
  if (rest.length > 0)
    groups.push({
      key: 'rest',
      title: titled ? 'Claude Code' : null,
      note: null,
      closed: false,
      agents: rest,
    });
  const closed = own.length > 0;
  const examples = agents.filter((a) => !a.worktree && a.example);
  if (examples.length > 0)
    groups.push({
      key: 'examples',
      title: 'Tests, examples and old code',
      note: 'Going by the names of their folders and files.',
      closed,
      agents: examples,
    });
  const copies = byFolder(
    agents.filter((a) => a.worktree),
    (a) => a.worktree?.folder ?? '',
  );
  for (const [folder, list] of copies)
    groups.push({
      key: `worktree ${folder}`,
      title: folder,
      note: `A git worktree of ${list[0]?.worktree?.of ?? 'a repository'}, so likely the same agents on another branch.`,
      closed,
      agents: list,
    });
  return groups;
}

/** Whether a group is open. One that stopped being closed has nothing to close it, however the person left it. */
export const isOpen = (group: AgentGroup, toggled: Record<string, boolean>): boolean =>
  !group.closed || toggled[group.key] === true;

/** The agents that saving all of them saves: those in view, but not Claude Code, which isn't one in the code. */
export const toSaveAll = (groups: AgentGroup[], toggled: Record<string, boolean>): FoundAgent[] =>
  groups
    .filter((g) => isOpen(g, toggled))
    .flatMap((g) => g.agents)
    .filter((a) => a.type !== 'claude-code');

/** How many agents were found and not saved, and how many of each kind when there is more than one. */
export function foundText(agents: FoundAgent[]): string {
  const elsewhere = agents.filter((a) => a.example || a.worktree);
  const claude = agents.filter((a) => a.type === 'claude-code' && !elsewhere.includes(a));
  const inCode = agents.length - elsewhere.length - claude.length;
  const kinds = [
    ...(elsewhere.some((a) => a.example && !a.worktree) ? ['tests', 'examples', 'old code'] : []),
    ...(elsewhere.some((a) => a.worktree) ? ['worktrees'] : []),
  ];
  const parts = [
    ...(inCode > 0 ? [`${String(inCode)} in your code`] : []),
    ...(claude.length > 0 ? ['Claude Code'] : []),
    ...(elsewhere.length > 0 ? [`${String(elsewhere.length)} in ${listOf(kinds, 'or')}`] : []),
  ];
  return `${String(agents.length)} more found${parts.length > 1 ? `: ${listOf(parts, 'and')}` : ''}`;
}

/** What an agent is. Its file is said apart, so not here as well. */
export function whatIs(agent: FoundAgent, saved: boolean): string {
  if (!agent.about)
    return `${frameworkName(agent.type)}${saved && !agent.file ? ', saved in gg-eval.yaml' : ''}`;
  const where = ` in ${agent.file ?? ''}`;
  return !saved && agent.file && agent.about.endsWith(where)
    ? agent.about.slice(0, -where.length)
    : agent.about;
}

/** Said under the Claude Code entry, which could be taken for a mistake next to the agents in the code. */
export const claudeCodeNote = (agent: FoundAgent): string | null =>
  agent.type === 'claude-code'
    ? `Not an agent in your code: Claude Code itself, with this repository's ${agent.file ?? 'files'}.`
    : null;
