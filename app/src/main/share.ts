import path from 'node:path';
import type { CatalogEntry, RunResult, ShareOptions, TaskOutcomeName } from '../shared/api';
// The app's Corridor colours, light and dark, with system fonts: the app's own would take more than the rest of the
// file. The window's policy allows this stylesheet by its hash, for the preview: see vite.renderer.config.mts.
import shareCss from './share.css?raw';

/**
 * A run's result as a file to give to someone: one page of HTML that holds everything it shows, and the same as JSON
 * for a later version of the app to read. Built here from what the engine said, never from the window.
 *
 * What goes in is picked field by field. Nothing from the run's log is: not the questions, the answers or the steps,
 * and not the errors, which can quote them. Nor any path, or the repository's name unless the person asks for it.
 */
export interface SharedRun {
  kind: 'gg-eval result';
  format: 1;
  eval: { id: string; title: string; version: string | null; tasks: number };
  agent: { name: string; type: string | null; model: string | null };
  grader: string | null;
  customer: string | null;
  /** When the run started, in ISO 8601, as the engine gave it. */
  when: string;
  /** Tasks that ran. */
  ran: number;
  graded: number;
  counts: { correct: number; incorrect: number; notAttempted: number | null; failed: number };
  likely: [number, number] | null;
  published: { who: string; score: number; setup: string; source: string; readOn: string }[];
  publishedGrader: string | null;
  publishedCustomer: string | null;
  publishedNote: string | null;
  tasks: { id: string; outcome: TaskOutcomeName; epoch: number | null }[] | null;
  ggEval: { ran: string | null; made: string | null };
  repository: string | null;
}

const countOf = (result: RunResult, name: string): number =>
  result.scores.find((s) => s.name === name)?.count ?? 0;

export function sharedRun(
  result: RunResult,
  entry: CatalogEntry | null,
  engineVersion: string | null,
  repo: string,
  options: ShareOptions,
): SharedRun {
  const notAttempted = result.scores.some((s) => s.name === 'not_attempted')
    ? countOf(result, 'not_attempted')
    : null;
  return {
    kind: 'gg-eval result',
    format: 1,
    eval: {
      id: result.evalId,
      title: entry?.title ?? result.evalId,
      version: result.evalVersion,
      tasks: result.evalTasks,
    },
    agent: { name: result.agent, type: result.agentType, model: result.agentModel },
    grader: result.grader,
    customer: result.userModel,
    when: result.when,
    ran: result.tasks?.length ?? result.graded + result.errors.length,
    graded: result.graded,
    counts: {
      correct: countOf(result, 'correct'),
      incorrect: countOf(result, 'incorrect'),
      notAttempted,
      failed: result.errors.length,
    },
    likely: result.likely,
    published: (entry?.published ?? []).map((p) => ({
      who: p.who,
      score: p.score,
      setup: p.setup,
      source: p.source,
      readOn: p.readOn,
    })),
    publishedGrader: result.publishedGrader,
    publishedCustomer: result.publishedUserModel,
    publishedNote: entry?.publishedNote ?? null,
    tasks: result.tasks?.map((t) => ({ id: t.id, outcome: t.outcome, epoch: t.epoch })) ?? null,
    ggEval: { ran: result.ggEvalVersion, made: engineVersion },
    repository: options.repository ? path.basename(repo) : null,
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

export const SHARE_STYLE = shareCss.trim();

/** The page's policy: nothing loads, from anywhere, and nothing runs. Only its own styles apply. */
export const SHARE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

/** The name the Save dialog suggests: agent, eval and the day it ran, in characters any system takes. */
export function shareFileName(run: SharedRun): string {
  const part = (text: string) =>
    text
      .normalize('NFKD')
      .replace(/[^A-Za-z0-9._-]+/g, '-')
      .replace(/^[-.]+|-+$/g, '')
      .slice(0, 60) || 'run';
  return `${part(run.agent.name)}-${part(run.eval.id)}-${part(day(run.when))}.html`;
}

/** The day the run started, where it ran: the date part of the time the engine gave. */
const day = (when: string): string => (/^\d{4}-\d{2}-\d{2}/.exec(when)?.[0] ?? when).slice(0, 10);

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

function longDay(when: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(when);
  if (!m) return when;
  return `${String(Number(m[3]))} ${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

const OUTCOME_NAMES: Record<TaskOutcomeName, string> = {
  correct: 'correct',
  incorrect: 'wrong',
  not_attempted: 'not attempted',
  error: 'failed',
  not_graded: 'not graded',
};

const percent = (share: number): string => `${String(Math.round(share * 100))}%`;
const count = (n: number): string => n.toLocaleString('en-US');

/** The page. Every value from the run goes through `escapeHtml`, or `scriptJson` for the data. */
export function shareHtml(run: SharedRun): string {
  const h = escapeHtml;
  const share = run.graded > 0 ? run.counts.correct / run.graded : null;
  const facts: [string, string | null][] = [
    ['Eval', `${run.eval.title}${run.eval.version ? `, version ${run.eval.version}` : ''}`],
    ['Agent', `${run.agent.name}${run.agent.type ? ` (${run.agent.type})` : ''}`],
    ['Model', run.agent.model],
    ['Grader', run.grader ?? (run.customer ? null : 'The eval checks the work itself')],
    ['Customer played by', run.customer],
    ['Ran', `${longDay(run.when)}, ${count(run.ran)} of the eval's ${count(run.eval.tasks)} tasks`],
    ['Repository', run.repository],
    ['gg-eval', run.ggEval.ran ? `Version ${run.ggEval.ran}` : 'Version not recorded'],
  ];
  const counts: [string, string, number | null][] = [
    ['correct', 'Correct', run.counts.correct],
    ['incorrect', 'Wrong', run.counts.incorrect],
    ['not_attempted', 'Not attempted', run.counts.notAttempted],
    ['error', 'Failed', run.counts.failed],
  ];
  const title = `${run.agent.name} on ${run.eval.title}`;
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
    '<p class="kicker">gg-eval result</p>',
    `<h1>${h(title)}</h1>`,
    `<p class="muted">${h(longDay(run.when))}</p>`,
    '</header>',
    '<section class="score" aria-label="Score">',
    share === null
      ? '<p class="big">No graded tasks</p>'
      : `<p class="big">${percent(share)}</p><p>${h(count(run.counts.correct))} of ${h(count(run.graded))} graded tasks correct</p>`,
    run.likely
      ? `<p class="muted">Likely ${percent(run.likely[0])} to ${percent(run.likely[1])} on the whole eval</p>`
      : '',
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
    ...tasks(run),
    '<footer>',
    `<p>Made with gg-eval${run.ggEval.made ? ` ${h(run.ggEval.made)}` : ''}. This file holds the run's scores and how each task ended. It holds nothing that the agent was asked or said.</p>`,
    '</footer>',
    '</main>',
    `<script type="application/json" id="gg-eval-result">${scriptJson(run)}</script>`,
    '</body>',
    '</html>',
    '',
  ];
  return lines.filter((line) => line !== '').join('\n');
}

function published(run: SharedRun): string[] {
  if (run.published.length === 0) return [];
  const h = escapeHtml;
  const setup = [
    run.publishedGrader ? `graded by ${run.publishedGrader}` : null,
    run.publishedCustomer ? `with ${run.publishedCustomer} as the customer` : null,
  ].filter((s) => s !== null);
  return [
    '<section aria-labelledby="published">',
    '<h2 id="published">Published scores</h2>',
    setup.length > 0 ? `<p class="muted">Published results were ${h(setup.join(', '))}.</p>` : '',
    run.publishedNote ? `<p class="muted">${h(run.publishedNote)}</p>` : '',
    '<table>',
    '<thead><tr><th scope="col">Who</th><th scope="col" class="num">Score</th><th scope="col">Setup</th><th scope="col">Source</th></tr></thead>',
    '<tbody>',
    ...run.published.map(
      (p) =>
        `<tr><td>${h(p.who)}</td><td class="num">${percent(p.score)}</td><td>${h(p.setup)}</td><td>${source(p.source)}<span class="muted read">read ${h(p.readOn)}</span></td></tr>`,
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
    if (u.protocol === 'https:') return `<a href="${h(u.href)}" rel="noreferrer">${h(u.host)}</a>`;
  } catch {
    // Shown as text below.
  }
  return h(url);
}

function tasks(run: SharedRun): string[] {
  if (run.tasks === null) return [];
  const h = escapeHtml;
  const epochs = run.tasks.some((t) => t.epoch !== null);
  return [
    '<section aria-labelledby="tasks">',
    `<h2 id="tasks">Tasks (${h(count(run.tasks.length))})</h2>`,
    '<p class="muted">By their ids in the eval, so the same tasks can be found in another run.</p>',
    '<table class="tasks">',
    `<thead><tr><th scope="col">Task</th>${epochs ? '<th scope="col">Epoch</th>' : ''}<th scope="col">Outcome</th></tr></thead>`,
    '<tbody>',
    ...run.tasks.map(
      (t) =>
        `<tr><td><code>${h(t.id)}</code></td>${epochs ? `<td class="num">${h(String(t.epoch ?? 1))}</td>` : ''}<td><span class="dot ${t.outcome}"></span>${OUTCOME_NAMES[t.outcome]}</td></tr>`,
    ),
    '</tbody>',
    '</table>',
    '</section>',
  ];
}
