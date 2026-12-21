import { describe, expect, it } from 'vitest';
import { folderButton, roleName, sameTask, scrolls, tokensLine } from '../src/renderer/transcript';

describe('the transcript helpers', () => {
  it("name the button after each system's file manager", () => {
    expect(folderButton('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Electron/45')).toBe(
      'Show in Finder',
    );
    expect(folderButton('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Electron/45')).toBe(
      'Show in Explorer',
    );
    expect(folderButton('Mozilla/5.0 (X11; Linux x86_64) Electron/45')).toBe('Show in folder');
  });

  it('name who said each message', () => {
    expect(['system', 'user', 'assistant', 'tool'].map((r) => roleName(r as never))).toEqual([
      'System',
      'User',
      'Agent',
      'Tool',
    ]);
  });

  it('match a task by its id and epoch, the first when there is one', () => {
    expect(sameTask({ id: '1', epoch: null }, { id: '1', epoch: 1 })).toBe(true);
    expect(sameTask({ id: '1', epoch: 2 }, { id: '1', epoch: 1 })).toBe(false);
  });

  it("say each model's tokens", () => {
    expect(tokensLine([])).toBeNull();
    expect(tokensLine([{ who: 'a', total: 1234 }])).toBe('a 1,234');
  });

  it('let long text scroll', () => {
    expect(scrolls('short')).toBe(false);
    expect(scrolls('x'.repeat(1201))).toBe(true);
    expect(scrolls('x\n'.repeat(15))).toBe(true);
  });
});
