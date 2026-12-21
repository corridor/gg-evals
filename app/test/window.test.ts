import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { placeWindow, readSaved, SIZE, writeSaved } from '../src/main/window-place';
import { COMMANDS, parseCommand, parseWindowState } from '../src/shared/window';

describe('commands from the menu bar', () => {
  it('passes each command on the list', () => {
    for (const command of COMMANDS) {
      const message = command === 'open-recent' ? { command, folder: '/a' } : { command };
      expect(parseCommand(message)).toEqual(message);
    }
  });

  it.each([
    null,
    'open-folder',
    [],
    {},
    { command: 'quit' },
    { command: 'OPEN-FOLDER' },
    { command: 'open-folder', folder: '/a' },
    { command: 'open-recent' },
    { command: 'open-recent', folder: '' },
    { command: 'open-recent', folder: 7 },
    { command: 'open-recent', folder: 'x'.repeat(5000) },
    { command: 'show-run', extra: true },
    { command: '__proto__' },
  ])('refuses %j', (message) => {
    expect(parseCommand(message)).toBeNull();
  });
});

describe('what the window reports', () => {
  const good = { canStart: true, canCancel: false, theme: 'dark', section: 'evals', folder: '/a' };

  it('passes a state of the right shape', () => {
    expect(parseWindowState(good)).toEqual(good);
    expect(parseWindowState({ ...good, folder: null })).toEqual({ ...good, folder: null });
  });

  it.each([
    ['not an object', 'state'],
    ['an array', []],
    ['a missing key', { canStart: true, canCancel: false, theme: 'dark', section: 'evals' }],
    ['an extra key', { ...good, run: 'rm -rf' }],
    ['a string for a flag', { ...good, canStart: 'yes' }],
    ['an unknown theme', { ...good, theme: 'sepia' }],
    ['an unknown section', { ...good, section: 'settings' }],
    ['an empty folder', { ...good, folder: '' }],
    ['a folder that is not a string', { ...good, folder: ['/a'] }],
  ])('refuses %s', (_why, state) => {
    expect(parseWindowState(state)).toBeNull();
  });
});

describe('where the window opens', () => {
  const main = { x: 0, y: 25, width: 1512, height: 920 };
  const right = { x: 1512, y: 0, width: 1920, height: 1080 };

  it('opens at the usual size in the middle of the main screen the first time', () => {
    expect(placeWindow(null, [main])).toEqual({ width: SIZE.width, height: SIZE.height });
  });

  it('opens where it was', () => {
    const was = { x: 1700, y: 100, width: 1200, height: 800 };
    expect(placeWindow(was, [main, right])).toEqual(was);
  });

  it('moves and shrinks to fit the screen it is mostly on', () => {
    expect(placeWindow({ x: 1300, y: -50, width: 3000, height: 700 }, [main, right])).toEqual({
      x: 1512,
      y: 0,
      width: 1920,
      height: 700,
    });
  });

  it('goes back to the main screen when its screen is gone', () => {
    expect(placeWindow({ x: 1700, y: 100, width: 1200, height: 800 }, [main])).toEqual({
      width: 1200,
      height: 800,
    });
    expect(placeWindow({ x: 1450, y: 100, width: 1000, height: 800 }, [main])).toEqual({
      width: 1000,
      height: 800,
    });
  });

  it('is never smaller than the layouts allow', () => {
    expect(placeWindow({ x: 10, y: 40, width: 300, height: 200 }, [main])).toEqual({
      x: 10,
      y: 40,
      width: SIZE.minWidth,
      height: SIZE.minHeight,
    });
  });

  it('keeps its title bar on a screen shorter than the smallest window, and runs off the bottom', () => {
    // 1366 by 768 at 125% with a taskbar.
    const short = { x: 0, y: 0, width: 1093, height: 574 };
    expect(placeWindow({ x: 50, y: 20, width: 1100, height: 760 }, [short])).toEqual({
      x: 0,
      y: 0,
      width: Math.max(SIZE.minWidth, 1093),
      height: SIZE.minHeight,
    });
    const narrow = { x: 200, y: 40, width: 800, height: 500 };
    expect(placeWindow({ x: 250, y: 60, width: 950, height: 650 }, [narrow])).toEqual({
      x: 200,
      y: 40,
      width: SIZE.minWidth,
      height: SIZE.minHeight,
    });
  });

  it('keeps where it was and the theme in a file, and starts afresh from a damaged one', () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-window-'));
    const file = path.join(dir, 'window.json');
    try {
      expect(readSaved(file)).toEqual({ bounds: null, maximized: false, theme: 'system' });
      const kept = {
        bounds: { x: 1, y: 2, width: 1000, height: 700 },
        maximized: true,
        theme: 'dark' as const,
      };
      writeSaved(file, kept);
      expect(readSaved(file)).toEqual(kept);
      fs.writeFileSync(file, '{"bounds":{"x":"1"},"maximized":"yes","theme":"sepia"}');
      expect(readSaved(file)).toEqual({ bounds: null, maximized: false, theme: 'system' });
      fs.writeFileSync(file, 'not json');
      expect(readSaved(file)).toEqual({ bounds: null, maximized: false, theme: 'system' });
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});
