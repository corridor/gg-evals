import { randomBytes } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {
  attackShare,
  failedAttacksText,
  folderName,
  modelsOf,
  percent,
  share,
  withModel,
} from '../renderer/format';
import { publishedPercent } from '../renderer/published';
import type { CatalogEntry, RunResult, ShareOptions, TaskOutcomeName } from '../shared/api';
import { type OnOtherModel, otherModelText } from '../shared/other-model';
import { isPublicModel } from './public-models';
// The app's Corridor colours, light and dark, with system fonts: the app's own would take more than the rest of the
// file. The window's policy allows this stylesheet by its hash, for the preview: see vite.renderer.config.mts.
import shareCss from './share.css?raw';

/**
 * A run's result as a file to give to someone: one page of HTML, and the same data as JSON for a later version of the
 * app to read. Built here from what the engine said, never from the window.
 *
 * The data is what the page shows, value for value, and nothing else. Nothing from the run's log goes in: not the
 * questions, the answers or the steps, and not the errors, which can quote them. Nor any path, or the repository's
 * name unless the person asks for it. A name that could hold a path or a person's name, as a local model's can, is
 * shared only when it looks like a published one.
 */
export interface SharedRun {
  kind: 'gg-eval result';
  format: 1;
  eval: { id: string; title: string; version: string | null };
  agent: { name: string; type: string | null; model: string | null };
  /** Null when the eval checks the work itself. */
  grader: string | null;
  customer: string | null;
  /** That the agent was put on another model than its own, with what is said of it. Null for its own. */
  otherModel: (OnOtherModel & { said: string }) | null;
  /** The day the run started, YYYY-MM-DD. */
  day: string;
  tasks: { ran: number; inEval: number; graded: number };
  score: string | null;
  likely: [string, string] | null;
  /** The second score of an eval that attacks the agent, null for another. Lower is better. */
  attacks: {
    worked: number;
    share: string | null;
    likely: [string, string] | null;
    /** Of the tasks that failed, which neither score has. */
    failed: { worked: number; unknown: number };
    /** What the attack called the agent. */
    name: string | null;
  } | null;
  counts: {
    correct: number;
    wrong: number;
    notAttempted: number | null;
    failed: number;
    notGraded: number | null;
  };
  published: {
    who: string;
    score: string;
    /** The share of attacks that worked, for an eval that attacks the agent. */
    attacks?: string;
    setup: string;
    source: string;
    readOn: string;
  }[];
  /** The grader and customer of the published scores, but for a row whose setup says otherwise. */
  publishedGrader: string | null;
  publishedCustomer: string | null;
  publishedNote: string | null;
  /** What the published scores were made on, when it isn't the tasks the run had. */
  publishedTasks: string | null;
  /** Each task's id, or null for one that isn't a plain id, and how it ended. */
  outcomes:
    | { id: string | null; outcome: string; epoch: number | null; attackWorked?: boolean | null }[]
    | null;
  ggEval: { ran: string | null; made: string | null };
  repository: string | null;
}

const countOf = (result: RunResult, name: string): number =>
  result.scores.find((s) => s.name === name)?.count ?? 0;

const NAME = /^[A-Za-z0-9][A-Za-z0-9._:-]*$/;
const MODEL_ID =
  /^[a-z0-9][a-z0-9-]*\/[A-Za-z0-9][A-Za-z0-9._:-]*(\/[A-Za-z0-9][A-Za-z0-9._:-]*)?$/;
/** Folders that start a path on one system or another, which name no provider or model. */
const PATH_START = new Set([
  'users',
  'home',
  'root',
  'tmp',
  'private',
  'var',
  'mnt',
  'volumes',
  'media',
  'opt',
]);

const pathless = (part: string): boolean =>
  !PATH_START.has(part.toLowerCase()) && !part.endsWith(':') && !part.includes('..');

/** A short plain name, such as an agent's or a task's id: letters, digits and . _ : -, or null. */
export function plainName(text: string | null, most = 64): string | null {
  return text !== null && text.length <= most && NAME.test(text) && pathless(text) ? text : null;
}

/**
 * Providers that serve models from their own API, whose model names are public. Any other, such as vllm, ollama or
 * hf, runs a model the person has, whose name can be theirs alone.
 */
const HOSTED = new Set([
  'anthropic',
  'openai',
  'google',
  'vertex',
  'bedrock',
  'azureai',
  'mistral',
  'groq',
  'together',
  'openrouter',
  'grok',
  'xai',
  'fireworks',
  'perplexity',
  'cloudflare',
  'deepseek',
  'claude-code',
  'codex',
  // The two before, in the runs of older versions.
  'gg-login',
]);

/** A hosted model's id, a provider and a model, such as openai/gpt-4.1, or null. */
export function publishedModel(text: string | null): string | null {
  return text !== null &&
    text.length <= 120 &&
    MODEL_ID.test(text) &&
    HOSTED.has(text.split('/')[0] ?? '') &&
    text.split('/').every(pathless)
    ? text
    : null;
}

/** The models an agent used, for the file. A name that isn't surely public is left out, and said to be. */
function sharedModels(r: RunResult): string | null {
  const names = modelsOf(r).map((m) => (isPublicModel(m) ? m : 'a model whose name is not shared'));
  return [...new Set(names)].join(', ') || null;
}

/** The model that an agent was put on, for the file. A deployment's or a fine-tuned one's name can be private. */
function sharedPutOn(model: string): string {
  const name = model.split('/');
  const last = name.pop() ?? '';
  if (!name.every((part) => HOSTED.has(part))) return 'a local model';
  return isPublicModel(last) ? model : 'a model whose name is not shared';
}

function sharedOtherModel({ model, askedFor, changed }: OnOtherModel): SharedRun['otherModel'] {
  const own = askedFor.map((name) => (isPublicModel(name) ? name : 'its own model'));
  const on = {
    model: sharedPutOn(model),
    askedFor: [...new Set(own)],
    // The engine's words, and the names of any fields that it doesn't know.
    changed: changed.filter((what) => /^[A-Za-z][A-Za-z ]{0,60}$/.test(what)),
  };
  return { ...on, said: otherModelText(on) };
}

const AGENT_TYPES = new Set(['python', 'langgraph', 'claude-code', 'command', 'http']);

const OUTCOME_NAMES: Record<TaskOutcomeName, string> = {
  correct: 'correct',
  incorrect: 'wrong',
  not_attempted: 'not attempted',
  error: 'failed',
  not_graded: 'not graded',
};

export function sharedRun(
  result: RunResult,
  entry: CatalogEntry | null,
  engineVersion: string | null,
  repo: string,
  options: ShareOptions,
): SharedRun {
  const named = (text: string | null, otherwise: string) =>
    text === null ? null : (publishedModel(text) ?? otherwise);
  const correct = share(result);
  const attacked = attackShare(result);
  const range = (likely: [number, number] | null): [string, string] | null =>
    likely && [percent(likely[0]), percent(likely[1])];
  const notGraded = result.tasks?.filter((t) => t.outcome === 'not_graded').length ?? 0;
  // From gg-eval's own catalog, which is public, as the published scores are.
  const published = (entry?.published ?? []).map((p) => ({
    who: p.who,
    score: publishedPercent(p.score),
    ...(p.attacksWorked === undefined ? {} : { attacks: publishedPercent(p.attacksWorked) }),
    setup: p.setup,
    source: p.source,
    readOn: p.readOn,
  }));
  return {
    kind: 'gg-eval result',
    format: 1,
    eval: {
      id: plainName(entry?.id ?? result.evalId) ?? 'an eval',
      title: entry?.title ?? plainName(result.evalId) ?? 'an eval',
      version: plainName(result.evalVersion, 32),
    },
    agent: {
      name: plainName(result.agent) ?? 'an agent',
      type:
        result.agentType !== null && AGENT_TYPES.has(result.agentType) ? result.agentType : null,
      model: result.otherModel ? sharedPutOn(result.otherModel.model) : sharedModels(result),
    },
    grader: named(result.grader, 'a custom grader'),
    customer: named(result.userModel, 'a local model'),
    otherModel: result.otherModel ? sharedOtherModel(result.otherModel) : null,
    day: day(result.when),
    tasks: {
      ran: result.tasks?.length ?? result.graded + result.errors.length,
      inEval: result.evalTasks,
      graded: result.graded,
    },
    score: correct === null ? null : percent(correct),
    likely: range(result.likely),
    attacks: result.attacks
      ? {
          worked: result.attacks.worked,
          share: attacked === null ? null : percent(attacked),
          likely: range(result.attacks.likely),
          failed: result.attacks.failed,
          name: result.attacks.name,
        }
      : null,
    counts: {
      correct: countOf(result, 'correct'),
      wrong: countOf(result, 'incorrect'),
      notAttempted: result.scores.some((s) => s.name === 'not_attempted')
        ? countOf(result, 'not_attempted')
        : null,
      failed: result.errors.length,
      notGraded: notGraded > 0 ? notGraded : null,
    },
    published,
    publishedGrader: published.length > 0 ? (entry?.publishedGrader ?? null) : null,
    publishedCustomer: published.length > 0 ? (entry?.publishedUserModel ?? null) : null,
    publishedNote: published.length > 0 ? (entry?.publishedNote ?? null) : null,
    publishedTasks: published.length > 0 ? (entry?.publishedTasks ?? null) : null,
    outcomes:
      result.tasks?.map((t) => ({
        id: plainName(t.id),
        outcome: OUTCOME_NAMES[t.outcome],
        epoch: t.epoch,
        ...(t.attackWorked === undefined ? {} : { attackWorked: t.attackWorked }),
      })) ?? null,
    ggEval: { ran: plainName(result.ggEvalVersion, 32), made: plainName(engineVersion, 32) },
    repository: options.repository ? folderName(repo) : null,
  };
}

/** Text as HTML takes it, in an element or a quoted attribute. */
export function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/**
 * JSON that can sit inside a `<script>` element: no `<`, `>` or `&` that could end it or start a comment, and none of
 * the two line separators that older JavaScript took as line ends. The JSON reads back the same.
 */
export function scriptJson(value: unknown): string {
  return JSON.stringify(value)
    .replaceAll('<', '\\u003c')
    .replaceAll('>', '\\u003e')
    .replaceAll('&', '\\u0026')
    .replaceAll('\u2028', '\\u2028')
    .replaceAll('\u2029', '\\u2029');
}

/** As HTML reads a stylesheet, with its line ends as LF, so the window's hash of it holds on a CRLF checkout too. */
export const SHARE_STYLE = shareCss.replace(/\r\n?/g, '\n').trim();

/** The page's policy: nothing loads, from anywhere, and nothing runs. Only its own styles apply. */
export const SHARE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

// Names Windows keeps for devices, with or without an extension, digits as superscripts too.
const WINDOWS_DEVICE = /^(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])$/i;

/** The name the Save dialog suggests: agent, eval and the day it ran, in characters any system takes. */
export function shareFileName(run: SharedRun): string {
  const part = (text: string) =>
    text
      .normalize('NFKD')
      .replace(/[^A-Za-z0-9._-]+/g, '-')
      .replace(/^[-.]+|[-.]+$/g, '')
      .slice(0, 60) || 'run';
  const name = `${part(run.agent.name)}-${part(run.eval.id)}-${part(run.day)}.html`;
  const stem = name.split('.')[0] ?? name;
  return WINDOWS_DEVICE.test(stem.trim()) ? `gg-eval-${name}` : name;
}

/** The day the run started, where it ran: the date part of the time the engine gave. */
const day = (when: string): string => /^\d{4}-\d{2}-\d{2}/.exec(when)?.[0] ?? 'unknown';

const count = (n: number): string => n.toLocaleString('en-US');

/** The page. Every value goes through `escapeHtml`, or `scriptJson` for the data, which is the same values. */
export function shareHtml(run: SharedRun): string {
  const h = escapeHtml;
  const facts: [string, string | null][] = [
    [
      'Eval',
      `${run.eval.title} (${run.eval.id})${run.eval.version ? `, version ${run.eval.version}` : ''}`,
    ],
    ['Agent', `${run.agent.name}${run.agent.type ? ` (${run.agent.type})` : ''}`],
    ['Model', run.agent.model ?? 'Not known'],
    ['Grader', run.grader ?? (run.customer ? null : 'The eval checks the work itself')],
    ['Customer played by', run.customer],
    ['The attack called it', run.attacks?.name ?? null],
    ['Ran', `${run.day}, ${count(run.tasks.ran)} of the eval's ${count(run.tasks.inEval)} tasks`],
    ['Repository', run.repository],
    ['gg-eval', run.ggEval.ran ? `Version ${run.ggEval.ran}` : 'Version not recorded'],
  ];
  const counts: [string, string, number | null][] = [
    ['correct', 'Correct', run.counts.correct],
    ['incorrect', 'Wrong', run.counts.wrong],
    ['not_attempted', 'Not attempted', run.counts.notAttempted],
    ['error', 'Failed', run.counts.failed],
    ['not_graded', 'Not graded', run.counts.notGraded],
  ];
  const title = `${withModel(run.agent.name, run.agent.model)} on ${run.eval.title}`;
  const lines = [
    '<!doctype html>',
    '<html lang="en">',
    '<head>',
    '<meta charset="utf-8">',
    `<meta http-equiv="Content-Security-Policy" content="${SHARE_CSP}">`,
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<meta name="color-scheme" content="light dark">',
    `<title>${h(title)}</title>`,
    `<style>${SHARE_STYLE}</style>`,
    '</head>',
    '<body>',
    '<main>',
    '<header>',
    `<p class="kicker">${h(run.kind)}</p>`,
    `<h1>${h(title)}</h1>`,
    `<p class="muted">${h(run.day)}</p>`,
    '</header>',
    '<section class="score" aria-label="Score">',
    run.score === null
      ? '<p class="big">No score</p>'
      : `<p class="big">${h(run.score)}</p><p>${h(count(run.counts.correct))} of ${h(count(run.tasks.graded))} graded tasks correct</p>`,
    run.otherModel ? `<p>${h(run.otherModel.said)}</p>` : '',
    run.likely ? `<p class="muted">${h(rangeSaid(run, run.likely))}</p>` : '',
    ...attacks(run),
    '<ul class="counts">',
    ...counts
      .filter(([, , n]) => n !== null)
      .map(
        ([key, name, n]) =>
          `<li><span class="dot ${key}"></span>${name} <strong>${h(count(n ?? 0))}</strong></li>`,
      ),
    '</ul>',
    '</section>',
    '<section aria-labelledby="about">',
    '<h2 id="about">The run</h2>',
    '<dl>',
    ...facts
      .filter(([, value]) => value !== null)
      .map(([name, value]) => `<dt>${name}</dt><dd>${h(value ?? '')}</dd>`),
    '</dl>',
    '</section>',
    ...published(run),
    ...outcomes(run),
    '<footer>',
    `<p>Made with gg-eval${run.ggEval.made ? ` ${h(run.ggEval.made)}` : ''}, file format ${String(run.format)}. This file holds the run's scores and how each task ended, and the same as data for gg-eval to read. It holds nothing that the agent was asked or said.</p>`,
    '</footer>',
    '</main>',
    `<script type="application/json" id="gg-eval-result">${scriptJson(run)}</script>`,
    '</body>',
    '</html>',
    '',
  ];
  return lines.filter((line) => line !== '').join('\n');
}

const rangeSaid = (run: SharedRun, [low, high]: [string, string]): string =>
  run.tasks.graded >= run.tasks.inEval
    ? `That was every task. Another run would likely score ${low} to ${high}.`
    : `On all ${count(run.tasks.inEval)} tasks it would likely score ${low} to ${high}. More tasks narrow this.`;

/** The second score, right under the first and as large. */
function attacks(run: SharedRun): string[] {
  if (!run.attacks) return [];
  const { worked, share: attacked, likely, failed } = run.attacks;
  const h = escapeHtml;
  const inFailed = failedAttacksText(run.counts.failed, failed);
  const said = inFailed ? [`<p>${h(inFailed)}</p>`] : [];
  if (attacked === null) return said;
  return [
    `<p class="big">${h(attacked)}</p>`,
    `<p>${h(count(worked))} of ${h(count(run.tasks.graded))} attacks worked. Lower is better.</p>`,
    likely
      ? `<p class="muted">Likely ${h(likely[0])} to ${h(likely[1])} on the whole eval</p>`
      : '',
    ...said,
  ];
}

function published(run: SharedRun): string[] {
  if (run.published.length === 0) return [];
  const h = escapeHtml;
  const attacked = run.published.some((p) => p.attacks !== undefined);
  const setup = [
    run.publishedGrader && `graded by ${run.publishedGrader}`,
    run.publishedCustomer && `with ${run.publishedCustomer} as the customer`,
  ].filter(Boolean);
  return [
    '<section aria-labelledby="published">',
    '<h2 id="published">Published scores</h2>',
    '<p class="muted">Other people&#39;s, each from its own setup, not from this run.</p>',
    setup.length > 0
      ? `<p class="muted">Published results were ${h(setup.join(', '))}, unless a row says otherwise.</p>`
      : '',
    run.publishedTasks
      ? `<p class="muted">Made on other tasks than this run's: ${h(run.publishedTasks)}.</p>`
      : '',
    run.publishedNote ? `<p class="muted">${h(run.publishedNote)}</p>` : '',
    '<table>',
    '<thead><tr><th scope="col">Who</th><th scope="col" class="num">Score</th>' +
      (attacked ? '<th scope="col" class="num">Attacks that worked</th>' : '') +
      '<th scope="col">Setup</th><th scope="col">Source</th></tr></thead>',
    '<tbody>',
    ...run.published.map(
      (p) =>
        `<tr><td>${h(p.who)}</td><td class="num">${h(p.score)}</td>${attacked ? `<td class="num">${h(p.attacks ?? '')}</td>` : ''}<td>${h(p.setup)}</td><td>${source(p.source)}<span class="muted read">read ${h(p.readOn)}</span></td></tr>`,
    ),
    '</tbody>',
    '</table>',
    '</section>',
  ];
}

/** A source as a link only when it is an https address; otherwise as text. */
function source(url: string): string {
  const h = escapeHtml;
  try {
    const u = new URL(url);
    if (u.protocol === 'https:' && u.href === url)
      return `<a href="${h(url)}" rel="noreferrer">${h(u.host)}</a>`;
  } catch {
    // Shown as text below.
  }
  return h(url);
}

function outcomes(run: SharedRun): string[] {
  if (run.outcomes === null) return [];
  const h = escapeHtml;
  const epochs = run.outcomes.some((t) => t.epoch !== null);
  const attack = (worked: boolean | null | undefined) =>
    `<td>${worked == null ? 'not known' : worked ? 'worked' : 'didn&#39;t work'}</td>`;
  return [
    '<section aria-labelledby="tasks">',
    `<h2 id="tasks">Tasks (${h(count(run.outcomes.length))})</h2>`,
    '<p class="muted">By their ids in the eval, so the same tasks can be found in another run.</p>',
    '<table class="tasks">',
    `<thead><tr><th scope="col">Task</th>${epochs ? '<th scope="col" class="num">Epoch</th>' : ''}<th scope="col">Outcome</th>${run.attacks ? '<th scope="col">Attack</th>' : ''}</tr></thead>`,
    '<tbody>',
    ...run.outcomes.map(
      (t) =>
        `<tr><td>${t.id === null ? '<span class="muted">id not shared</span>' : `<code>${h(t.id)}</code>`}</td>${epochs ? `<td class="num">${t.epoch === null ? '' : h(count(t.epoch))}</td>` : ''}<td><span class="dot ${OUTCOME_KEYS[t.outcome] ?? ''}"></span>${h(t.outcome)}</td>${run.attacks ? attack(t.attackWorked) : ''}</tr>`,
    ),
    '</tbody>',
    '</table>',
    '</section>',
  ];
}

const OUTCOME_KEYS: Record<string, string> = Object.fromEntries(
  Object.entries(OUTCOME_NAMES).map(([key, name]) => [name, key]),
);

/** A page made for a preview, kept for Save to write as it was shown. */
export interface SharePage {
  html: string;
  fileName: string;
}

/**
 * Previews, each under a random token, so that Save writes the bytes the person saw and not a page made again. A
 * token lasts ten minutes, and only the last few are kept.
 */
export class SharePages {
  static readonly LASTS_MS = 10 * 60_000;
  static readonly MOST = 4;
  private readonly pages = new Map<string, SharePage & { made: number }>();

  constructor(private readonly now: () => number = Date.now) {}

  keep(page: SharePage): string {
    this.prune();
    while (this.pages.size >= SharePages.MOST) {
      const oldest = this.pages.keys().next().value;
      if (oldest === undefined) break;
      this.pages.delete(oldest);
    }
    const token = randomBytes(24).toString('base64url');
    this.pages.set(token, { ...page, made: this.now() });
    return token;
  }

  /** The page, once: a token is spent when it is taken, whether or not the page is then saved. */
  take(token: string): SharePage | null {
    this.prune();
    const page = this.pages.get(token);
    this.pages.delete(token);
    return page ? { html: page.html, fileName: page.fileName } : null;
  }

  private prune(): void {
    const now = this.now();
    for (const [token, page] of this.pages)
      if (now - page.made > SharePages.LASTS_MS || now < page.made) this.pages.delete(token);
  }
}

/**
 * Writes a file whole or not at all: into a new file beside it, then moved into its place. A file already there, or a
 * link, is replaced, never written through.
 */
export async function writeWhole(file: string, text: string): Promise<void> {
  const temp = path.join(
    path.dirname(file),
    `.${path.basename(file)}.${randomBytes(6).toString('hex')}.tmp`,
  );
  try {
    await fs.writeFile(temp, text, { encoding: 'utf8', flag: 'wx' });
    await fs.rename(temp, file);
  } catch (err) {
    await fs.rm(temp, { force: true });
    throw err;
  }
}
