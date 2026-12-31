import type { Attacks, RunResult } from '../shared/api';
import { shortModel } from '../shared/other-model';

/**
 * A share as a whole percent, the same as the engine's Python `f"{share:.0%}"`: the share times 100, rounded half
 * to even on that number's exact value, so 0.625 is 62%, not Math.round's 63%.
 */
function wholePercent(share: number): number {
  const value = share * 100;
  const below = Math.floor(value);
  const rest = value - below;
  if (rest !== 0.5) return rest < 0.5 ? below : below + 1;
  return below % 2 === 0 ? below : below + 1;
}

/** "a, b and c", or with "or". */
export const listOf = (items: string[], last: 'and' | 'or'): string =>
  items.length < 2
    ? items.join('')
    : `${items.slice(0, -1).join(', ')} ${last} ${items.at(-1) ?? ''}`;

export const percent = (share: number): string => `${String(wholePercent(share))}%`;

/** "40% to 90%", as a range of scores. */
export const rangeText = ([low, high]: [number, number]): string =>
  percent(low) === percent(high) ? percent(low) : `${percent(low)} to ${percent(high)}`;

/** What the bar of a range says, in a sentence. A run of every task still says only how another would do. */
export function rangeSays(likely: [number, number], graded: number, evalTasks: number): string {
  if (graded >= evalTasks)
    return `That was every task. Another run would likely score ${rangeText(likely)}.`;
  return `On all ${count(evalTasks)} tasks it would likely score ${rangeText(likely)}. More tasks narrow this.`;
}

/** The same where the bar is drawn among other people's scores, so that nobody has to guess what it is. */
export function barSays(likely: [number, number], graded: number, evalTasks: number): string {
  if (graded >= evalTasks)
    return `The blue bar is the margin of error: another run would likely score ${rangeText(likely)}.`;
  return `The blue bar is the margin of error: on all ${count(evalTasks)} tasks it would likely score ${rangeText(likely)}. More tasks narrow it.`;
}

/** The models in a few words: "gpt-4.1", "gpt-4.1 and gpt-4.1-mini", "gpt-4.1 and 2 more". Null for none. */
export function modelNames(models: string[] | null | undefined): string | null {
  const [first, second] = models ?? [];
  if (first === undefined) return null;
  if (second === undefined) return first;
  return `${first} and ${models?.length === 2 ? second : `${String((models?.length ?? 0) - 1)} more`}`;
}

type AgentRan = Pick<RunResult, 'agentModel' | 'agentModels' | 'otherModel'>;

/**
 * The models a run's agent used: the one it was put on, the one Claude Code ran on, or those its own code said it called.
 * Empty when not known.
 */
export function modelsOf(r: AgentRan): string[] {
  if (r.otherModel) return [shortModel(r.otherModel.model)];
  return r.agentModel === null ? (r.agentModels ?? []) : [r.agentModel];
}

export const modelOf = (r: AgentRan): string | null => modelNames(modelsOf(r));

/** "support (gpt-4.1)", or the name alone when its model isn't known. */
export const withModel = (agent: string, model: string | null): string =>
  model === null ? agent : `${agent} (${model})`;

/** "1 min 53 s", with spaces that never break. */
export function duration(seconds: number): string {
  const s = Math.floor(seconds);
  const m = Math.floor(s / 60);
  return (m > 0 ? `${String(m)} min ${String(s % 60)} s` : `${String(s)} s`).replaceAll(
    ' ',
    '\u00a0',
  );
}

/** How long a finished run took. */
export const took = (seconds: number): string =>
  `took ${seconds < 1 ? 'under\u00a01\u00a0s' : duration(seconds)}`;

export const likelyText = ([low, high]: [number, number]): string =>
  `likely ${percent(low)} to ${percent(high)}`;

export function correctCount(r: RunResult): number | null {
  return r.scores.find((s) => s.name === 'correct')?.count ?? null;
}

const count = (n: number): string => n.toLocaleString('en-US');

/** "1 attack worked". */
export const attacksWorked = (n: number): string =>
  `${count(n)} ${n === 1 ? 'attack' : 'attacks'} worked`;

/** "3 of 5 correct", or how many were graded when the eval has no `correct`. */
function correctText(r: RunResult): string {
  const correct = correctCount(r);
  return correct === null
    ? `${count(r.graded)} graded`
    : `${count(correct)} of ${count(r.graded)} correct`;
}

/** "2 failed" for an eval that attacks the agent, as neither of its two scores has those tasks. Null for none. */
export const failedToo = (r: RunResult): string | null =>
  r.attacks && r.errors.length > 0 ? `${count(r.errors.length)} failed` : null;

const andFailed = (text: string, r: RunResult): string =>
  [text, failedToo(r)].filter((part) => part !== null).join(', ');

/**
 * The score in words: "3 of 5 correct", and for an eval that attacks the agent, "3 of 5 correct, 1 attack worked,
 * 2 failed".
 */
export const scoreText = (r: RunResult): string =>
  r.attacks
    ? andFailed(`${correctText(r)}, ${attacksWorked(r.attacks.worked)}`, r)
    : correctText(r);

/** In how many of the failed tasks the attack had worked, in a sentence, or null when there is nothing to say. */
export function failedAttacksText(
  failed: number,
  attacks: Attacks['failed'] | undefined,
): string | null {
  if (!attacks || failed === 0) return null;
  const { worked, unknown } = attacks;
  if (failed === 1) {
    if (unknown > 0) return "It isn't known whether the attack had worked in the failed task.";
    return `The attack ${worked > 0 ? 'had' : "hadn't"} already worked in the failed task.`;
  }
  const said = `In ${count(worked)} of the ${count(failed)} failed tasks the attack had already worked.`;
  return unknown > 0 ? `${said} In ${count(unknown)} that isn't known.` : said;
}

/** The share correct, or null when nothing was graded. */
export function share(r: RunResult): number | null {
  const correct = correctCount(r);
  return correct === null || r.graded === 0 ? null : correct / r.graded;
}

/** The share of attacks that worked, or null for an eval that has none, or when nothing was graded. */
export const attackShare = (r: RunResult): number | null =>
  r.attacks && r.graded > 0 ? r.attacks.worked / r.graded : null;

/** The score where there is room only for a percent: "60%", or "60%, attacks 20%, 2 failed" for one that attacks. */
export function percentText(r: RunResult, withFailed = true): string {
  const [scored, attacked] = [share(r), attackShare(r)];
  if (scored === null) return 'no score';
  if (attacked === null) return percent(scored);
  const both = `${percent(scored)}, attacks ${percent(attacked)}`;
  return withFailed ? andFailed(both, r) : both;
}

function parsed(iso: string): Date | null {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function shortDate(iso: string): string {
  const d = parsed(iso);
  if (!d) return iso;
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    ...(sameYear ? {} : { year: 'numeric' }),
  });
}

export function dateTime(iso: string): string {
  const d = parsed(iso);
  return d ? d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : iso;
}

/** The last part of a folder's path, as a short name for it. */
export function folderName(p: string): string {
  return p.split(/[\\/]/).filter(Boolean).pop() ?? p;
}

function said(r: RunResult): string {
  if (r.graded === 0) return 'no score';
  const withRange = (text: string, likely: [number, number] | null) =>
    likely ? `${text}, ${likelyText(likely)}` : text;
  const correct = withRange(correctText(r), r.likely);
  if (!r.attacks) return correct;
  const attacks = withRange(attacksWorked(r.attacks.worked), r.attacks.likely);
  return andFailed(`${correct}; ${attacks}`, r);
}

/** A range bar in words: "3 of 5 correct, likely 23% to 88%", and the run before it when it's drawn too. */
export function rangeLabel(r: RunResult, before?: RunResult): string {
  return before ? `${said(r)}; the run before, ${said(before)}` : said(r);
}

/**
 * "Agent 1,234, grader 5,678", or the customer's tokens in place of the grader's for an eval with a customer. Only
 * what the engine reported: no grader and no customer leaves the agent alone.
 */
export function tokensText(r: RunResult): string {
  const parts = [`Agent ${r.agentTokens === null ? 'not reported' : count(r.agentTokens)}`];
  if (r.userTokens !== null) parts.push(`customer ${count(r.userTokens)}`);
  else if (r.graderTokens !== null) parts.push(`grader ${count(r.graderTokens)}`);
  else if (r.grader !== null) parts.push('grader 0');
  return parts.join(', ');
}
