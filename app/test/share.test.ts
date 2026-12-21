import { createHash } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import {
  escapeHtml,
  SHARE_CSP,
  SHARE_STYLE,
  type SharedRun,
  scriptJson,
  sharedRun,
  shareFileName,
  shareHtml,
} from '../src/main/share';
import type { CatalogEntry, RunResult } from '../src/shared/api';
import { contentSecurityPolicy } from '../vite.renderer.config.mjs';

const repo = '/Users/alice-secret/code/acme-secret-repo';

/** A run with something to hide in every field that mustn't go in the file. */
const result: RunResult = {
  evalId: 'simpleqa_verified',
  agent: 'research </script><script>alert(1)</script> "bot" \'é\' 漢字',
  when: '2026-12-20T10:00:00-08:00',
  scores: [
    { name: 'correct', count: 3 },
    { name: 'incorrect', count: 1 },
    { name: 'not_attempted', count: 1 },
  ],
  graded: 5,
  likely: [0.23, 0.88],
  errors: [
    'Task 9 failed: sk-ant-SECRET-KEY in /Users/alice-secret/code/acme-secret-repo/agent.py',
  ],
  grader: 'gg-login/claude-sonnet-5-5',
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
  ],
  agentType: 'langgraph',
  agentModel: null,
  evalVersion: '1-A',
  ggEvalVersion: '0.1.0',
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
      who: 'A model & co',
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
};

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
    // Before anything that could load: right after the charset.
    expect(html.indexOf('Content-Security-Policy')).toBeLessThan(html.indexOf('<style>'));
    expect(html.match(/<script\b[^>]*>/g)).toEqual([
      '<script type="application/json" id="gg-eval-result">',
    ]);
    for (const loads of ['<link', '<img', '<iframe', 'src=', 'url(', '@import', '@font-face'])
      expect(html).not.toContain(loads);
  });

  it('escapes every value, and the data reads back as it was', () => {
    const html = page();
    expect(html).not.toContain('<script>alert(1)');
    expect(html).not.toContain('<b>x</b>');
    expect(html).toContain(
      'research &lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt; &quot;bot&quot; &#39;é&#39; 漢字',
    );
    expect(html).toContain('<code>&lt;b&gt;x&lt;/b&gt;</code>');
    expect(html).toContain('A model &amp; co');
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
      // Not the tokens or the catalog's note on the run, which aren't on the list either.
      expect(html).not.toContain('5678');
      expect(html).not.toContain('A note from the catalog.');
    }
    expect(page()).not.toContain('acme-secret-repo');
    expect(shared().repository).toBeNull();
    // Asked for, the folder's name and no more.
    expect(shared(true).repository).toBe('acme-secret-repo');
    expect(page(true)).toContain('<dt>Repository</dt><dd>acme-secret-repo</dd>');
  });

  it('has what the list says: the eval, the agent, the score, the published scores and each task', () => {
    const run: SharedRun = shared();
    expect(run.eval).toEqual({
      id: 'simpleqa_verified',
      title: 'SimpleQA Verified',
      version: '1-A',
      tasks: 1000,
    });
    expect(run.agent.type).toBe('langgraph');
    expect(run.counts).toEqual({ correct: 3, incorrect: 1, notAttempted: 1, failed: 1 });
    expect(run.ran).toBe(6);
    expect(run.ggEval).toEqual({ ran: '0.1.0', made: '0.2.0' });
    expect(run.published.map((p) => p.who)).toEqual(['A model & co', 'Not a link']);
    const text = page()
      .replace(/<[^>]+>/g, ' ')
      .replace(/\s+/g, ' ');
    for (const said of [
      'SimpleQA Verified, version 1-A',
      '(langgraph)',
      'gg-login/claude-sonnet-5-5',
      '20 December 2026, 6 of the eval&#39;s 1,000 tasks',
      '60%',
      '3 of 5 graded tasks correct',
      'Likely 23% to 88% on the whole eval',
      'Correct 3',
      'Wrong 1',
      'Not attempted 1',
      'Failed 1',
      'Published scores',
      '72%',
      'read 2026-11-01',
      'Tasks (6)',
      '17 correct',
      '9 failed',
      'Version 0.1.0',
      'Made with gg-eval 0.2.0.',
    ])
      expect(text).toContain(said);
  });

  it('is named for the agent, the eval and the day, in plain characters', () => {
    expect(shareFileName(shared())).toBe(
      'research-script-script-alert-1-script-bot-e-simpleqa_verified-2026-12-20.html',
    );
    const plain = { ...shared(), agent: { name: '../../x', type: null, model: null } };
    expect(shareFileName(plain)).toBe('x-simpleqa_verified-2026-12-20.html');
  });

  it('names the model that played the customer, for an eval with no grader', () => {
    const html = shareHtml(
      sharedRun(
        {
          ...result,
          grader: null,
          userModel: 'gg-login/claude-sonnet-5-5',
          agentModel: 'claude-opus-5-5',
        },
        entry,
        null,
        repo,
        { repository: false },
      ),
    );
    expect(html).toContain('<dt>Customer played by</dt><dd>gg-login/claude-sonnet-5-5</dd>');
    expect(html).toContain('<dt>Model</dt><dd>claude-opus-5-5</dd>');
    expect(html).not.toContain('<dt>Grader</dt>');
    expect(html).toContain('<p>Made with gg-eval. ');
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
    expect(old.ran).toBe(6);
  });

  it("draws in the app's preview, whose window allows its stylesheet and no other inline style", () => {
    const style = /<style>([\s\S]*?)<\/style>/.exec(page())?.[1] ?? '';
    expect(style).toBe(SHARE_STYLE);
    const hash = `'sha256-${createHash('sha256').update(style).digest('base64')}'`;
    const styles = contentSecurityPolicy(false)
      .split('; ')
      .find((d) => d.startsWith('style-src'));
    expect(styles).toBe(`style-src 'self' ${hash}`);
  });
});
