import { describe, expect, it } from 'vitest';
import { graderLabel, graderNote, hasGrader, runNeedsLogin } from '../src/renderer/grader';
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

describe('runNeedsLogin', () => {
  const question = { kind: 'question' };
  const tools = { kind: 'tools' };

  it('needs gg-login to grade with the default grader, or a gg-login one', () => {
    expect(runNeedsLogin(question, null, 'python')).toBe(true);
    expect(runNeedsLogin(question, 'gg-login/gpt-6.1-terra', 'langgraph')).toBe(true);
  });

  it("doesn't with a grader on an API key", () => {
    expect(runNeedsLogin(question, PUBLISHED, 'python')).toBe(false);
  });

  it('needs it for a Claude Code agent, whatever grades', () => {
    expect(runNeedsLogin(question, PUBLISHED, 'claude-code')).toBe(true);
  });

  it('never for an eval that checks the work itself, which has no grader', () => {
    expect(hasGrader(tools)).toBe(false);
    expect(hasGrader(question)).toBe(true);
    expect(runNeedsLogin(tools, null, 'python')).toBe(false);
    expect(runNeedsLogin(tools, null, null)).toBe(false);
  });
});
