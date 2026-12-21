import { describe, expect, it } from 'vitest';
import {
  againGrader,
  graderLabel,
  graderNote,
  guideShown,
  hasGrader,
  loginBlocks,
  loginNeeds,
} from '../src/renderer/grader';
import { graderModelProblem } from '../src/shared/api';

const PUBLISHED = 'openai/gpt-4.1-2025-04-14';
const status = (clis: string[]) => ({
  version: '1',
  ggLogin: { running: true, clis, start: 'node x' },
});

describe('graderLabel', () => {
  it("names the person's own CLI when no grader is named, Claude Code first as the engine picks", () => {
    expect(graderLabel('', PUBLISHED, status(['claude', 'codex']))).toBe('Grader: Claude Code');
    expect(graderLabel(' ', PUBLISHED, status(['codex']))).toBe('Grader: Codex');
    expect(graderLabel('', PUBLISHED, null)).toBe('Grader: gg-login');
  });

  it('says when the grader is the published one, and names any other', () => {
    expect(graderLabel(PUBLISHED, PUBLISHED, null)).toBe('Grader: published');
    expect(graderLabel('anthropic/claude-sonnet-4-5', PUBLISHED, null)).toBe(
      'Grader: claude-sonnet-4-5',
    );
  });
});

describe('graderNote', () => {
  it("speaks up only when the eval has a published grader and this isn't it", () => {
    expect(graderNote(null, PUBLISHED)).toMatch(/may not compare/);
    expect(graderNote('gg-login/claude-sonnet-5-5', PUBLISHED)).toMatch(/may not compare/);
    expect(graderNote(PUBLISHED, PUBLISHED)).toBeNull();
    expect(graderNote(null, null)).toBeNull();
  });
});

describe('graderModelProblem', () => {
  it('takes what the engine takes, gg-login included, and not the agent itself', () => {
    expect(graderModelProblem(PUBLISHED)).toBeNull();
    expect(graderModelProblem('gg-login/gpt-6.1-terra')).toBeNull();
    expect(graderModelProblem('gg-agent/research')).toMatch(/your agent/);
    expect(graderModelProblem('gpt-4.1')).toMatch(/PROVIDER\/MODEL/);
  });
});

describe('whether a run needs gg-login', () => {
  const question = { kind: 'question' };
  const tools = { kind: 'tools' };

  it('needs gg-login to grade with the default grader, or a gg-login one', () => {
    expect(loginNeeds(question, null, 'python') !== null).toBe(true);
    expect(loginNeeds(question, 'gg-login/gpt-6.1-terra', 'langgraph') !== null).toBe(true);
  });

  it("doesn't with a grader on an API key", () => {
    expect(loginNeeds(question, PUBLISHED, 'python') !== null).toBe(false);
  });

  it('needs it for a Claude Code agent, whatever grades', () => {
    expect(loginNeeds(question, PUBLISHED, 'claude-code') !== null).toBe(true);
  });

  it('never for an eval that checks the work itself, which has no grader', () => {
    expect(hasGrader(tools)).toBe(false);
    expect(hasGrader(question)).toBe(true);
    expect(loginNeeds(tools, null, 'python') !== null).toBe(false);
    expect(loginNeeds(tools, null, null) !== null).toBe(false);
  });
});

describe('loginNeeds and loginBlocks', () => {
  const question = { kind: 'question' };
  const login = (running: boolean, clis: string[]) => ({ running, clis, start: 'node x' });

  it('takes either CLI for the default grader, as the engine grades with whichever it finds', () => {
    expect(loginBlocks(login(true, ['codex']), loginNeeds(question, null, 'python'))).toBe(false);
    expect(loginBlocks(login(true, []), loginNeeds(question, null, 'python'))).toBe(true);
    expect(loginBlocks(login(false, []), loginNeeds(question, null, 'python'))).toBe(true);
  });

  it('needs the CLI a gg-login grader names, as the engine picks it: Codex for gpt- models, else Claude Code', () => {
    const codexOnly = login(true, ['codex']);
    expect(
      loginBlocks(codexOnly, loginNeeds(question, 'gg-login/claude-sonnet-5-5', 'python')),
    ).toBe(true);
    expect(loginBlocks(codexOnly, loginNeeds(question, 'gg-login/gpt-6.1-terra', 'python'))).toBe(
      false,
    );
    expect(
      loginBlocks(
        login(true, ['claude']),
        loginNeeds(question, 'gg-login/gpt-6.1-terra', 'python'),
      ),
    ).toBe(true);
  });

  it('needs Claude Code for a Claude Code agent, even with a grader on an API key', () => {
    const needs = loginNeeds(question, PUBLISHED, 'claude-code');
    expect(needs?.clis).toEqual(['claude']);
    expect(loginBlocks(login(true, ['codex']), needs)).toBe(true);
    expect(loginBlocks(login(true, ['claude']), needs)).toBe(false);
  });

  it('blocks nothing that needs no gg-login', () => {
    expect(loginNeeds(question, PUBLISHED, 'python')).toBeNull();
    expect(loginNeeds({ kind: 'tools' }, null, 'python')).toBeNull();
    expect(loginBlocks(login(false, []), null)).toBe(false);
  });
});

describe('guideShown', () => {
  it('shows the guide when the person asked for it, even for a run that needs no gg-login', () => {
    expect(guideShown({ ready: false, needed: false, asked: true, guided: false })).toBe(true);
    expect(guideShown({ ready: false, needed: false, asked: false, guided: false })).toBe(false);
    expect(guideShown({ ready: false, needed: true, asked: false, guided: false })).toBe(true);
  });

  it('keeps it up once gg-login is ready, until it is put away', () => {
    expect(guideShown({ ready: true, needed: true, asked: false, guided: true })).toBe(true);
    expect(guideShown({ ready: true, needed: true, asked: false, guided: false })).toBe(false);
  });
});

describe('againGrader', () => {
  it("runs a saved run again with the engine's own choice when gg-login graded it, as a result can't say it was chosen", () => {
    expect(againGrader('gg-login/claude-sonnet-5-5')).toBeNull();
    expect(againGrader('gg-login/gpt-6.1-terra')).toBeNull();
  });

  it('keeps a grader on an API key, which the engine never picks by itself', () => {
    expect(againGrader(PUBLISHED)).toBe(PUBLISHED);
    expect(againGrader(null)).toBeNull();
  });
});
