import { describe, expect, it } from 'vitest';
import { feedbackUrl } from '../src/main/feedback';

describe('feedbackUrl', () => {
  it("opens a new issue with the app's version and the system, and nothing else", () => {
    const url = new URL(
      feedbackUrl({ version: '0.1.6', platform: 'darwin', release: '27.0.0', arch: 'arm64' }),
    );
    expect(url.origin + url.pathname).toBe('https://github.com/corridor/gg-evals/issues/new');
    expect([...url.searchParams.keys()]).toEqual(['body']);
    expect(url.searchParams.get('body')).toBe(
      'What happened, or what would you like?\n\n\n\n---\ngg-eval 0.1.6 on macOS 27.0.0 (arm64)',
    );
  });
});
