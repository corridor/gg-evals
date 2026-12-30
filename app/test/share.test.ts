import { createHash } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  escapeHtml,
  plainName,
  publishedModel,
  SHARE_CSP,
  SHARE_STYLE,
  type SharedRun,
  SharePages,
  scriptJson,
  sharedRun,
  shareFileName,
  shareHtml,
  writeWhole,
} from '../src/main/share';
import type { CatalogEntry, RunResult } from '../src/shared/api';
import { contentSecurityPolicy, styleHash } from '../vite.renderer.config.mjs';

const repo = '/Users/alice-secret/code/acme-secret-repo';

/** A run with something to hide in every field that mustn't go in the file. */
const result: RunResult = {
  evalId: 'simpleqa_verified',
  agent: 'research',
  when: '2026-12-20T10:00:00-08:00',
  scores: [
    { name: 'correct', count: 4 },
    { name: 'incorrect', count: 1 },
    { name: 'not_attempted', count: 1 },
  ],
  graded: 6,
  likely: [0.23, 0.88],
  errors: [
    'Task 9 failed: sk-ant-SECRET-KEY in /Users/alice-secret/code/acme-secret-repo/agent.py',
  ],
  grader: 'claude-code/claude-sonnet-5-5',
  publishedGrader: 'openai/gpt-4.1-2025-04-14',
  userModel: null,
  publishedUserModel: null,
  note: 'A note from the catalog.',
  agentTokens: 1234,
  graderTokens: 5678,
  userTokens: null,
  fullRunTokens: 99999,
  evalTasks: 1000,
  log: `${repo}/.gg-eval/logs/2026-12-20T10-00-00_simpleqa-verified.eval`,
  tasks: [
    { id: '17', outcome: 'correct', epoch: null },
    { id: '<b>x</b>', outcome: 'incorrect', epoch: null },
    { id: '406', outcome: 'not_attempted', epoch: null },
    { id: '795', outcome: 'correct', epoch: null },
    { id: '184', outcome: 'correct', epoch: null },
    { id: '9', outcome: 'error', epoch: null },
    { id: 'what-is-the-capital-of-france', outcome: 'not_graded', epoch: null },
    { id: 'What is the capital of France?', outcome: 'correct', epoch: null },
  ],
  agentType: 'langgraph',
  agentModel: null,
  evalVersion: '1-A',
  ggEvalVersion: '0.1.0',
  agentOn: null,
  runOn: null,
  paidBy: { agent: null, grader: null, customer: null },
};

const entry: CatalogEntry = {
  id: 'simpleqa_verified',
  title: 'SimpleQA Verified',
  description: 'Short factual questions.',
  source: 'https://example.com/simpleqa',
  tasks: 1000,
  kind: 'question',
  needs: ['web'],
  tags: [],
  licenses: [],
  cantRun: null,
  publishedGrader: 'openai/gpt-4.1-2025-04-14',
  publishedUserModel: null,
  note: null,
  published: [
    {
      who: 'A model & co </script><script>alert(1)</script> "q" \'é\' 漢字',
      score: 0.721,
      setup: 'with search',
      source: 'https://example.com/leaderboard?a=1&b=2',
      readOn: '2026-11-01',
      also: null,
    },
    {
      who: 'Not a link',
      score: 0.5,
      setup: 'x',
      source: 'javascript:alert(1)',
      readOn: '2026-11-01',
      also: null,
    },
  ],
  publishedNote: 'Compare with care.',
  couldLookAdversarial: null,
};

const notALink = entry.published[1] ?? entry.published[0] ?? (undefined as never);

const shared = (repository = false) => sharedRun(result, entry, '0.2.0', repo, { repository });
const page = (repository = false) => shareHtml(shared(repository));

/** The data the page holds for a later version of the app. */
function embedded(html: string): unknown {
  const m = /<script type="application\/json" id="gg-eval-result">([\s\S]*?)<\/script>/.exec(html);
  if (!m?.[1]) throw new Error('no data');
  return JSON.parse(m[1]);
}

const VOID = new Set(['meta', 'br', 'link', 'img', 'input', 'hr']);
const RAW = new Set(['script', 'style', 'title']);

/**
 * A simple check that the page is well formed: a doctype first, each tag well formed with quoted attributes, every
 * element closed in order, and nothing in a script or style that ends it early.
 */
function wellFormed(html: string): string[] {
  const problems: string[] = [];
  if (!html.startsWith('<!doctype html>\n')) problems.push('no doctype first');
  const open: string[] = [];
  const tag =
    /<(\/?)([a-zA-Z][a-zA-Z0-9]*)((?:\s+[a-z-]+(?:="[^"<>]*")?)*)\s*>|<!doctype html>|<!--|<|>/g;
  let at = 0;
  for (let m = tag.exec(html); m !== null; m = tag.exec(html)) {
    if (m[0] === '<!doctype html>') continue;
    if (m[0] === '<' || m[0] === '>' || m[0] === '<!--') {
      problems.push(`a stray ${m[0]} at ${String(m.index)}`);
      continue;
    }
    const [, closing, name = ''] = m;
    if (closing) {
      if (open.pop() !== name) problems.push(`</${name}> closes the wrong element`);
    } else if (!VOID.has(name)) {
      open.push(name);
      if (RAW.has(name)) {
        // Raw text up to its own end tag, which must be the first `</` in it.
        const end = html.indexOf(`</${name}>`, tag.lastIndex);
        const body = html.slice(tag.lastIndex, end);
        if (end === -1 || body.includes('</')) problems.push(`<${name}> ends early or never`);
        tag.lastIndex = end;
      }
    }
    at = tag.lastIndex;
  }
  if (open.length > 0) problems.push(`left open: ${open.join(', ')}`);
  if (at === 0) problems.push('no tags');
  return problems;
}

/** Each value in the data, with where it is. */
function leaves(value: unknown, at = ''): [string, string | number][] {
  if (value === null) return [];
  if (typeof value === 'string' || typeof value === 'number') return [[at, value]];
  if (Array.isArray(value)) return value.flatMap((v, i) => leaves(v, `${at}[${String(i)}]`));
  return Object.entries(value as object).flatMap(([k, v]) => leaves(v, `${at}.${k}`));
}

/** The page without its data: what a person reads, and the links they can follow. */
const shown = (html: string) => html.slice(html.indexOf('<body>'), html.indexOf('<script'));

describe('a shared result', () => {
  it('is a well-formed page', () => {
    expect(wellFormed(page())).toEqual([]);
    expect(wellFormed(page(true))).toEqual([]);
    // The check finds what it looks for.
    expect(wellFormed('<!doctype html>\n<p><b>x</p></b>')).not.toEqual([]);
    expect(wellFormed('<!doctype html>\n<script>a</script><b></script>')).not.toEqual([]);
  });

  it('loads nothing and runs nothing, by its own policy', () => {
    const html = page();
    expect(SHARE_CSP).toBe("default-src 'none'; style-src 'unsafe-inline'; img-src data:");
    const policies = html.match(/<meta http-equiv="Content-Security-Policy" content="([^"]*)">/g);
    expect(policies).toEqual([
      `<meta http-equiv="Content-Security-Policy" content="${SHARE_CSP}">`,
    ]);
    expect(html.indexOf('Content-Security-Policy')).toBeLessThan(html.indexOf('<style>'));
    expect(html.match(/<script\b[^>]*>/gi)).toEqual([
      '<script type="application/json" id="gg-eval-result">',
    ]);
    for (const loads of ['<link', '<img', '<iframe', 'src=', 'url(', '@import', '@font-face'])
      expect(html).not.toContain(loads);
  });

  it('escapes every value, and the data reads back as it was', () => {
    const html = page();
    expect(html).not.toContain('<script>alert(1)');
    expect(html).toContain(
      'A model &amp; co &lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt; &quot;q&quot; &#39;é&#39; 漢字',
    );
    expect(html).toContain('href="https://example.com/leaderboard?a=1&amp;b=2"');
    // Only an https source is a link.
    expect(html).not.toContain('href="javascript');
    expect(embedded(html)).toEqual(shared());
  });

  it('keeps the data inside its script, whatever the values hold', () => {
    const tricky = { a: '</script><!-- <script>', b: '\u2028\u2029', c: 'é 漢字 😀', d: '"\'&' };
    const json = scriptJson(tricky);
    expect(json).not.toMatch(/[<>&\u2028\u2029]/);
    expect(JSON.parse(json)).toEqual(tricky);
    expect(escapeHtml(`<a href="x" title='y'>&</a>`)).toBe(
      '&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;',
    );
  });

  it('holds as data only what the page shows', () => {
    for (const html of [page(), page(true)]) {
      const data = leaves(embedded(html));
      expect(data.length).toBeGreaterThan(40);
      const missing = data.filter(([, v]) =>
        typeof v === 'number'
          ? !shown(html).includes(v.toLocaleString('en-US'))
          : !shown(html).includes(escapeHtml(v)),
      );
      expect(missing).toEqual([]);
    }
  });

  it("holds nothing it shouldn't: no paths or errors, and no repository unless asked", () => {
    for (const html of [page(), page(true)]) {
      for (const secret of [
        'alice',
        'sk-ant',
        'SECRET',
        '.gg-eval',
        '/Users',
        'agent.py',
        'Task 9 failed',
      ])
        expect(html).not.toContain(secret);
      expect(html).not.toContain('5678');
      expect(html).not.toContain('A note from the catalog.');
      // A task's id that is a question isn't shared.
      expect(html).not.toContain('capital of France?');
      expect(html).not.toContain('&lt;b&gt;');
    }
    expect(page()).not.toContain('acme-secret-repo');
    expect(shared().repository).toBeNull();
    expect(shared(true).repository).toBe('acme-secret-repo');
    expect(page(true)).toContain('<dt>Repository</dt><dd>acme-secret-repo</dd>');
  });

  it('shares a model only from a hosted provider, and an agent or version name only when plain', () => {
    for (const ok of [
      'openai/gpt-4.1-2025-04-14',
      'claude-code/claude-sonnet-5-5',
      'codex/gpt-6.1-terra',
      'gg-login/claude-sonnet-5-5',
      'anthropic/claude-opus-5-5',
      'openrouter/meta-llama/llama-3.1-8b',
      'bedrock/anthropic.claude-3:0',
      'grok/grok-4',
    ])
      expect(publishedModel(ok)).toBe(ok);
    for (const bad of [
      // Run where the person runs them, under names that can be theirs.
      'vllm/alice/checkpoint',
      'ollama/alice-personal:latest',
      'ollama/llama3:8b',
      'hf/meta-llama/Llama-3.1-8B',
      'sglang/x',
      'llama-cpp-python/x',
      'transformer_lens/x',
      'openai-api/acme/model',
      'mycorp/model',
      'openai/home/x',
      'vllm//Users/test-person/checkpoint',
      'vllm/Users/test-person',
      'vllm/home/ckpt',
      '/Users/test-person/model',
      'vllm/C:/x',
      'openai/',
      'openai//gpt',
      'openai/gpt 4',
      'OpenAI/gpt-4',
      'a/b/c/d',
      'vllm/../x',
      'vllm/~/x',
      'C:\\Users\\me\\model',
      'gpt-4',
    ])
      expect(publishedModel(bad)).toBeNull();
    expect(plainName('research')).toBe('research');
    for (const bad of ['research bot', '../x', '/Users/x', 'a/b', '', 'x'.repeat(65), 'home'])
      expect(plainName(bad)).toBeNull();

    const odd = sharedRun(
      {
        ...result,
        agent: 'my agent in /Users/test-person',
        agentType: '/Users/test-person/agent.py',
        agentModel: 'vllm//Users/test-person/checkpoint',
        grader: 'vllm//Users/test-person/checkpoint',
        userModel: 'local/home/test-person',
        evalVersion: '/Users/test-person',
        ggEvalVersion: '0.1.0 from /Users/test-person',
      },
      entry,
      '/Users/test-person/engine',
      repo,
      { repository: false },
    );
    expect(odd.agent).toEqual({
      name: 'an agent',
      type: null,
      model: 'a model whose name is not shared',
    });
    expect([odd.grader, odd.customer, odd.eval.version, odd.ggEval.ran, odd.ggEval.made]).toEqual([
      'a custom grader',
      'a local model',
      null,
      null,
      null,
    ]);
    for (const html of [shareHtml(odd), JSON.stringify(odd)])
      expect(html).not.toContain('test-person');
    const http = { ...result, agentType: 'http', agentModel: 'acme-secret-tune' };
    expect(sharedRun(http, entry, null, repo, { repository: false }).agent).toMatchObject({
      type: 'http',
      model: 'a model whose name is not shared',
    });
  });

  it.each([
    ['Claude Code said it ran', (m: string) => ({ agentModel: m })],
    ['an agent said it called', (m: string) => ({ agentModels: [m] })],
  ])('names a Claude model that %s only by the shape of a public name', (_, ran) => {
    const shared = (name: string) =>
      sharedRun({ ...result, ...ran(name) }, entry, null, repo, { repository: false });
    for (const name of [
      'claude-sonnet-5-5',
      'claude-sonnet-5-5-20260901',
      'claude-opus-4-20250514',
      'claude-3-7-sonnet-20250219',
      'claude-3-haiku-20240307',
      'claude-3-5-sonnet-latest',
      'claude-mythos-5',
      'sonnet',
      // Not out yet.
      'claude-opus-9-1',
      'claude-haiku-10',
    ])
      expect(shared(name).agent.model).toBe(name);
    for (const name of [
      'claude-alice',
      'claude-sonnet-alice',
      'claude-sonnet-5-5-alice',
      'claude-sonnet-5-5-1',
      'claude-sonnet-5-5-20260230',
      'claude-sonnet-5-5-20260901-2',
      'claude-sonnet-555',
      'claude-3-7-alice-20250219',
      'sonnet-20260901',
      'secret-tune',
      'vllm/alice/checkpoint',
    ]) {
      const one = shared(name);
      expect(one.agent.model).toBe('a model whose name is not shared');
      expect(shareHtml(one) + JSON.stringify(one)).not.toContain(name);
    }
  });

  it('names the models an agent said it called only when they are surely public', () => {
    const shared = (agentModels?: string[]) =>
      sharedRun({ ...result, agentModels }, entry, null, repo, { repository: false });
    const names = [
      'gpt-4.1-2025-04-14',
      'gpt-4o-mini',
      'claude-sonnet-5-5',
      'claude-haiku-4-5-20251001',
      'gemini-2.5-pro',
      'o3',
    ];
    expect(shared(names).agent.model).toBe(names.join(', '));
    const unsure = [
      'gpt-4.1-acme',
      'ft:gpt-4.1:acme::x',
      '/Users/test-person/m',
      'claude-alice',
      // Made of the parts of public names, and still a person's own.
      'gpt-4.1-10.0.0.7',
      'gpt-4.1-turbo-7',
      'claude-sonnet-5-5-20260230',
      'gpt-4.1-2026-13-01',
      'gpt-10.0.0.7-2025-04-14',
      'gpt-4.1-2025-04-14-2',
    ];
    for (const name of unsure) {
      const one = shared([name]);
      expect(one.agent.model).toBe('a model whose name is not shared');
      expect(shareHtml(one) + JSON.stringify(one)).not.toContain(name);
    }
    expect(shareHtml(shared(['gpt-4.1']))).toContain('<h1>research (gpt-4.1) on ');
    // Not known, it is said to be, and the title has the agent alone.
    const unknown = shareHtml(shared());
    expect(unknown).toContain('<dt>Model</dt><dd>Not known</dd>');
    expect(unknown).toContain('<h1>research on ');
  });

  it('says once whose grader or customer the published scores used, and leaves each row as written', () => {
    const tau: CatalogEntry = {
      ...entry,
      publishedGrader: null,
      publishedUserModel: 'openai/gpt-4.1-2025-04-14',
      published: [
        {
          ...notALink,
          who: 'Qwen',
          setup: 'tasks 1.0.1; customer GPT-5.2; run by Sierra',
        },
        { ...notALink, who: 'Old', setup: 'from the paper' },
      ],
    };
    const run = sharedRun(
      { ...result, grader: null, userModel: 'openai/gpt-4.1-2025-04-14' },
      tau,
      null,
      repo,
      {
        repository: false,
      },
    );
    const html = shareHtml(run);
    expect(html).toContain(
      'Published results were with openai/gpt-4.1-2025-04-14 as the customer, unless a row says otherwise.',
    );
    expect(html).toContain('<td>tasks 1.0.1; customer GPT-5.2; run by Sierra</td>');
    expect(html).toContain('<td>from the paper</td>');
    expect(shareHtml(shared())).toContain(
      'Published results were graded by openai/gpt-4.1-2025-04-14, unless a row says otherwise.',
    );
    // With no published scores, none of their setup goes in.
    const none = sharedRun(result, { ...tau, published: [] }, null, repo, { repository: false });
    expect([none.published, none.publishedCustomer, none.publishedNote]).toEqual([[], null, null]);
  });

  it('rounds as the app does: half to even, and published scores to a tenth', () => {
    const run = sharedRun(
      {
        ...result,
        scores: [
          { name: 'correct', count: 5 },
          { name: 'incorrect', count: 3 },
        ],
        graded: 8,
      },
      { ...entry, published: [{ ...notALink, score: 0.006 }] },
      null,
      repo,
      { repository: false },
    );
    expect(run.score).toBe('62%');
    expect(run.published[0]?.score).toBe('0.6%');
  });

  it('counts every task, those not graded too', () => {
    const run = shared();
    expect(run.counts).toEqual({ correct: 4, wrong: 1, notAttempted: 1, failed: 1, notGraded: 1 });
    expect(run.tasks.ran).toBe(8);
    expect(text(page())).toContain('Not graded 1');
    expect(
      run.counts.correct +
        run.counts.wrong +
        (run.counts.notAttempted ?? 0) +
        run.counts.failed +
        (run.counts.notGraded ?? 0),
    ).toBe(run.tasks.ran);
  });

  it('has what the list says: the eval, the agent, the score, the published scores and each task', () => {
    const run: SharedRun = shared();
    expect(run.eval).toEqual({
      id: 'simpleqa_verified',
      title: 'SimpleQA Verified',
      version: '1-A',
    });
    expect(run.agent).toEqual({ name: 'research', type: 'langgraph', model: null });
    expect(run.ggEval).toEqual({ ran: '0.1.0', made: '0.2.0' });
    expect(run.outcomes?.map((t) => t.id)).toEqual([
      '17',
      null,
      '406',
      '795',
      '184',
      '9',
      'what-is-the-capital-of-france',
      null,
    ]);
    const said = text(page());
    for (const part of [
      'SimpleQA Verified (simpleqa_verified), version 1-A',
      'research (langgraph)',
      'claude-code/claude-sonnet-5-5',
      "2026-12-20, 8 of the eval's 1,000 tasks",
      '67%',
      '4 of 6 graded tasks correct',
      'On all 1,000 tasks it would likely score 23% to 88%.',
      'Correct 4',
      'Wrong 1',
      'Not attempted 1',
      'Failed 1',
      'Published scores',
      '72.1%',
      'with search',
      'read 2026-11-01',
      'Tasks (8)',
      '17 correct',
      'id not shared wrong',
      '9 failed',
      'Version 0.1.0',
      'Made with gg-eval 0.2.0, file format 1.',
    ])
      expect(said).toContain(part);
  });

  it('is named for the agent, the eval and the day, in plain characters', () => {
    expect(shareFileName(shared())).toBe('research-simpleqa_verified-2026-12-20.html');
    const named = (name: string) =>
      shareFileName({ ...shared(), agent: { name, type: null, model: null } });
    expect(named('..')).toBe('run-simpleqa_verified-2026-12-20.html');
  });

  it("doesn't suggest a name Windows keeps for a device", () => {
    const named = (name: string) =>
      shareFileName({ ...shared(), agent: { name, type: null, model: null } });
    for (const device of [
      'CON.bot',
      'aux.dev',
      'nul.x',
      'COM1.test',
      'lpt9.a',
      'COM¹.test',
      'LPT³.x',
      'PRN.1',
    ])
      expect(named(device)).toMatch(/^gg-eval-/);
    for (const fine of ['CON', 'console.x', 'COM10.x', 'auxiliary.y', 'research'])
      expect(named(fine)).not.toMatch(/^gg-eval-/);
  });

  it("draws in the app's preview, whose window allows its stylesheet and no other inline style", () => {
    const style = /<style>([\s\S]*?)<\/style>/.exec(page())?.[1] ?? '';
    expect(style).toBe(SHARE_STYLE);
    const hash = `'sha256-${createHash('sha256').update(style).digest('base64')}'`;
    const styles = contentSecurityPolicy(false)
      .split('; ')
      .find((d) => d.startsWith('style-src'));
    expect(styles).toBe(`style-src 'self' ${hash}`);
    // As HTML reads it, CRLF as LF.
    expect(styleHash(SHARE_STYLE.replaceAll('\n', '\r\n'))).toBe(hash);
    expect(SHARE_STYLE).not.toContain('\r');
  });

  it('names the model that played the customer, for an eval with no grader', () => {
    const html = shareHtml(
      sharedRun(
        {
          ...result,
          grader: null,
          userModel: 'openai/gpt-4.1',
          agentModel: 'claude-opus-5-5',
        },
        entry,
        null,
        repo,
        { repository: false },
      ),
    );
    expect(html).toContain('<dt>Customer played by</dt><dd>openai/gpt-4.1</dd>');
    expect(html).toContain('<dt>Model</dt><dd>claude-opus-5-5</dd>');
    expect(html).not.toContain('<dt>Grader</dt>');
    expect(html).toContain('<p>Made with gg-eval, file format 1. ');
  });

  it('says what it can of a run from before the details were recorded', () => {
    const old = sharedRun(
      {
        ...result,
        agentType: null,
        evalVersion: null,
        ggEvalVersion: null,
        tasks: null,
        likely: null,
      },
      null,
      null,
      repo,
      { repository: false },
    );
    const html = shareHtml(old);
    expect(wellFormed(html)).toEqual([]);
    expect(html).toContain('<dd>Version not recorded</dd>');
    expect(html).not.toContain('Published scores');
    expect(html).not.toContain('Tasks (');
    expect(old.tasks.ran).toBe(7);
    expect(old.counts.notGraded).toBeNull();
  });
});

describe('previews kept for Save', () => {
  it('give back the page as it was made, once, under a token that lasts ten minutes', () => {
    let now = 1_000;
    const pages = new SharePages(() => now);
    const token = pages.keep({ html: 'a', fileName: 'a.html' });
    expect(token).toMatch(/^[A-Za-z0-9_-]{32}$/);
    expect(pages.take(token)).toEqual({ html: 'a', fileName: 'a.html' });
    expect(pages.take(token)).toBeNull();
    expect(pages.take('x'.repeat(32))).toBeNull();
    const later = pages.keep({ html: 'b', fileName: 'b.html' });
    now += SharePages.LASTS_MS + 1;
    expect(pages.take(later)).toBeNull();
  });

  it('keep only the last few', () => {
    const pages = new SharePages();
    const tokens = Array.from({ length: SharePages.MOST + 1 }, (_, i) =>
      pages.keep({ html: String(i), fileName: 'x.html' }),
    );
    expect(pages.take(tokens[0] ?? '')).toBeNull();
    expect(pages.take(tokens.at(-1) ?? '')?.html).toBe(String(SharePages.MOST));
    expect(new Set(tokens).size).toBe(tokens.length);
  });
});

describe('writing a saved page', () => {
  let dir = '';
  beforeEach(() => {
    dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-share-'));
  });
  afterEach(() => {
    fs.rmSync(dir, { recursive: true, force: true });
  });

  it('replaces a file whole, and a link rather than what it points to', async () => {
    const file = path.join(dir, 'result.html');
    fs.writeFileSync(file, 'x'.repeat(10_000));
    await writeWhole(file, 'new');
    expect(fs.readFileSync(file, 'utf8')).toBe('new');
    const elsewhere = path.join(dir, 'elsewhere.txt');
    fs.writeFileSync(elsewhere, 'keep');
    const link = path.join(dir, 'link.html');
    fs.symlinkSync(elsewhere, link);
    await writeWhole(link, 'page');
    expect(fs.readFileSync(elsewhere, 'utf8')).toBe('keep');
    expect(fs.lstatSync(link).isSymbolicLink()).toBe(false);
    expect(fs.readFileSync(link, 'utf8')).toBe('page');
    expect(fs.readdirSync(dir).sort()).toEqual(['elsewhere.txt', 'link.html', 'result.html']);
  });

  it('leaves nothing behind when it fails', async () => {
    const folder = path.join(dir, 'a-folder.html');
    fs.mkdirSync(folder);
    fs.writeFileSync(path.join(folder, 'inside'), '');
    await expect(writeWhole(folder, 'page')).rejects.toThrow();
    expect(fs.readdirSync(dir)).toEqual(['a-folder.html']);
  });
});

/** The page's text, as a person reads it. */
function text(html: string): string {
  return shown(html)
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ');
}
