import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  againGrader,
  cliNeeds,
  clisBlock,
  graderNote,
  hasGrader,
  sameGrader,
} from '../src/renderer/grader';
import { graderModelProblem, isDefaultGrader } from '../src/shared/api';

const PUBLISHED = 'openai/gpt-4.1-2025-04-14';
const clis = (usable: string[]) => {
  const one = (name: string) => ({
    found: usable.includes(name),
    version: null,
    signedIn: usable.includes(name) ? true : null,
    billing: usable.includes(name) ? ('plan' as const) : null,
  });
  return { claude: one('claude'), codex: one('codex') };
};
describe('graderNote', () => {
  it("speaks up only when the eval has a published grader and this isn't it", () => {
    expect(graderNote(null, PUBLISHED)).toMatch(/may not be comparable/);
    expect(graderNote('claude-code/claude-sonnet-5-5', PUBLISHED)).toMatch(/may not be comparable/);
    expect(graderNote(PUBLISHED, PUBLISHED)).toBeNull();
    expect(graderNote('openai/gpt-4.1', PUBLISHED)).toBeNull();
    expect(graderNote(null, null)).toBeNull();
  });
});

describe('graderModelProblem', () => {
  it('takes what the engine takes, Claude Code and Codex included, and not the agent itself', () => {
    expect(graderModelProblem(PUBLISHED)).toBeNull();
    expect(graderModelProblem('codex/gpt-6.1-terra')).toBeNull();
    expect(graderModelProblem('gg-login/gpt-6.1-terra')).toMatch(/called codex\/gpt-6.1-terra/);
    expect(graderModelProblem('gg-login/sonnet')).toMatch(/called claude-code\/sonnet/);
    expect(graderModelProblem('gg-agent/research')).toMatch(/your agent/);
    // The engine refuses these too.
    for (const bad of [
      'codex/--help',
      'codex/team/model',
      'Codex/gpt-6.1-terra',
      'claude-code/a+b',
    ])
      expect(graderModelProblem(bad)).toMatch(/claude-code\/MODEL or codex\/MODEL/);
    expect(graderModelProblem('gpt-4.1')).toMatch(/PROVIDER\/MODEL/);
  });
});

describe('whether a run needs Claude Code or Codex', () => {
  const question = { kind: 'question' };
  const tools = { kind: 'tools' };

  it('needs one to grade with the default grader, or with a model of its own', () => {
    expect(cliNeeds(question, null, 'python') !== null).toBe(true);
    expect(cliNeeds(question, 'codex/gpt-6.1-terra', 'langgraph') !== null).toBe(true);
  });

  it("doesn't with a grader on an API key", () => {
    expect(cliNeeds(question, PUBLISHED, 'python') !== null).toBe(false);
  });

  it('needs it for a Claude Code agent, whatever grades', () => {
    expect(cliNeeds(question, PUBLISHED, 'claude-code') !== null).toBe(true);
  });

  it('never for an eval that checks the work itself, which has no grader', () => {
    expect(hasGrader(tools)).toBe(false);
    expect(hasGrader(question)).toBe(true);
    expect(cliNeeds(tools, null, 'python') !== null).toBe(false);
    expect(cliNeeds(tools, null, null) !== null).toBe(false);
  });
});

describe("a tools eval's customer", () => {
  const retail = { kind: 'tools', customerHasTools: false };

  it('needs Claude Code when that plays it', () => {
    const needs = cliNeeds(retail, null, 'python', null, 'claude-code/claude-sonnet-5-5');
    expect(needs).toEqual({ any: false, clis: ['claude'] });
    expect(clisBlock(clis([]), needs)).toBe(true);
    expect(clisBlock(clis(['codex']), needs)).toBe(true);
    expect(clisBlock(clis(['claude']), needs)).toBe(false);
  });

  it('needs neither with a model on an API key, or one that the engine refuses anyway', () => {
    expect(cliNeeds(retail, null, 'python', null, PUBLISHED)).toBeNull();
    expect(cliNeeds(retail, null, 'python', null, 'codex/gpt-6.1-terra')).toBeNull();
    const telecom = { ...retail, customerHasTools: true };
    expect(cliNeeds(telecom, null, 'python', null, 'claude-code/sonnet')).toBeNull();
  });
});

describe('cliNeeds and clisBlock', () => {
  const question = { kind: 'question' };

  it('takes either CLI for the default grader, as the engine grades with whichever it can use', () => {
    expect(clisBlock(clis(['codex']), cliNeeds(question, null, 'python'))).toBe(false);
    expect(clisBlock(clis([]), cliNeeds(question, null, 'python'))).toBe(true);
  });

  it('needs the CLI that a grader of its own names', () => {
    const codexOnly = clis(['codex']);
    expect(clisBlock(codexOnly, cliNeeds(question, 'claude-code/sonnet', 'python'))).toBe(true);
    expect(clisBlock(codexOnly, cliNeeds(question, 'codex/gpt-6.1-terra', 'python'))).toBe(false);
    expect(clisBlock(clis(['claude']), cliNeeds(question, 'codex/gpt-6.1-terra', 'python'))).toBe(
      true,
    );
  });

  it('needs Claude Code for a Claude Code agent, even with a grader on an API key', () => {
    const needs = cliNeeds(question, PUBLISHED, 'claude-code');
    expect(needs?.clis).toEqual(['claude']);
    expect(clisBlock(clis(['codex']), needs)).toBe(true);
    expect(clisBlock(clis(['claude']), needs)).toBe(false);
  });

  it("needs no sign-in for a Claude Code agent on the person's API key", () => {
    expect(cliNeeds(question, PUBLISHED, 'claude-code', 'api-key')).toBeNull();
    expect(cliNeeds(question, PUBLISHED, 'claude-code', 'sign-in')?.clis).toEqual(['claude']);
  });

  it('needs none for the grader that an eval that could look adversarial has yet to be given', () => {
    const bait = { kind: 'question', couldLookAdversarial: 'It has bait.' };
    expect(cliNeeds(bait, null, 'python')).toBeNull();
  });

  it('is held back by one that is signed out, and not by one that could not tell', () => {
    const needs = cliNeeds(question, null, 'claude-code');
    const claude = { found: true, version: null, billing: null };
    const { codex } = clis([]);
    expect(clisBlock({ claude: { ...claude, signedIn: false }, codex }, needs)).toBe(true);
    expect(clisBlock({ claude: { ...claude, signedIn: null }, codex }, needs)).toBe(false);
  });

  it('blocks nothing that needs neither', () => {
    expect(cliNeeds(question, PUBLISHED, 'python')).toBeNull();
    expect(cliNeeds({ kind: 'tools' }, null, 'python')).toBeNull();
    expect(clisBlock(clis([]), null)).toBe(false);
  });
});

describe('againGrader', () => {
  it("runs a saved run again with the engine's own choice when that is what graded it, by its name now or before", () => {
    for (const own of [
      'claude-code/claude-sonnet-5-5',
      'gg-login/claude-sonnet-5-5',
      'codex/gpt-6.1-terra',
      'gg-login/gpt-6.1-terra',
      // As Claude Code can say it.
      'claude-code/claude-sonnet-5-5-20260901',
    ])
      expect(againGrader(own)).toBeNull();
  });

  it("keeps another model of the person's own CLIs, by the name it has now", () => {
    expect(againGrader('codex/gpt-5.4-mini')).toBe('codex/gpt-5.4-mini');
    expect(againGrader('gg-login/gpt-5.4-mini')).toBe('codex/gpt-5.4-mini');
    expect(againGrader('gg-login/claude-opus-5-5')).toBe('claude-code/claude-opus-5-5');
  });

  it('knows the graders that the engine picks', () => {
    const engine = fs.readFileSync(
      path.join(import.meta.dirname, '../../engine/src/gg_eval/run.py'),
      'utf8',
    );
    const picks = /^GRADERS = (\{.*\})$/m.exec(engine)?.[1] ?? '{}';
    const graders = Object.values(JSON.parse(picks) as Record<string, string>);
    expect(graders).toHaveLength(2);
    expect(graders.every(isDefaultGrader)).toBe(true);
  });

  it('keeps a grader on an API key, which the engine never picks by itself', () => {
    expect(againGrader(PUBLISHED)).toBe(PUBLISHED);
    expect(againGrader(null)).toBeNull();
  });
});

describe('sameGrader', () => {
  it('knows a model by the name it had before', () => {
    expect(sameGrader('gg-login/claude-sonnet-5-5', 'claude-code/claude-sonnet-5-5')).toBe(true);
    expect(sameGrader('gg-login/gpt-6.1-terra', 'codex/gpt-6.1-terra')).toBe(true);
    expect(sameGrader('gg-login/gpt-6.1-terra', 'openai/gpt-6.1-terra')).toBe(false);
    expect(sameGrader(null, null)).toBe(true);
    expect(sameGrader(null, PUBLISHED)).toBe(false);
  });

  it('takes a name without a date for any version of that model, and two dates for two', () => {
    const [plain, first, second] = ['', '-20260901', '-20261101'].map(
      (date) => `claude-code/claude-sonnet-5-5${date}`,
    ) as [string, string, string];
    expect([sameGrader(plain, first), sameGrader(second, plain)]).toEqual([true, true]);
    expect([sameGrader(first, first), sameGrader(first, second)]).toEqual([true, false]);
    expect(sameGrader('openai/gpt-4.1', PUBLISHED)).toBe(true);
    expect(sameGrader('claude-code/claude-sonnet-5', plain)).toBe(false);
  });
});
