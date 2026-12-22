import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { beforeAll, describe, expect, it } from 'vitest';

// The page's modules reach for the preload's API when they load.
let Looking: typeof import('../src/renderer/AgentSetup').Looking;
beforeAll(async () => {
  (globalThis as { window?: unknown }).window = { ggEval: {} };
  ({ Looking } = await import('../src/renderer/AgentSetup'));
});

describe('Looking', () => {
  const said = (afterMs?: number) =>
    renderToStaticMarkup(createElement(Looking, { afterMs }, 'Looking through it…'));

  it('says what is looked for, and after a while that it still is', () => {
    expect(said()).toBe('Looking through it…');
    expect(said(0)).toBe('Still looking. A big folder can take a few minutes.');
  });
});
