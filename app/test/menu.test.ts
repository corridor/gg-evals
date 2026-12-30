import type { MenuItemConstructorOptions } from 'electron';
import { describe, expect, it } from 'vitest';
import {
  dockTemplate,
  LINKS,
  type MenuContext,
  menuTemplate,
  recentLabels,
  windowTitle,
} from '../src/main/menu';
import { NO_WINDOW, type WindowCommand, type WindowState } from '../src/shared/window';

type Item = MenuItemConstructorOptions;

function context(
  over: Partial<Omit<MenuContext, 'state'>> & { state?: Partial<WindowState> } = {},
) {
  const sent: WindowCommand[] = [];
  const opened: string[] = [];
  let cleared = 0;
  let feedback = 0;
  const ctx: MenuContext = {
    platform: 'darwin',
    packaged: true,
    recent: ['/Users/a/agents', '/Users/a/other'],
    send: (c) => sent.push(c),
    openLink: (url) => opened.push(url),
    sendFeedback: () => {
      feedback++;
    },
    clearRecent: () => {
      cleared++;
    },
    ...over,
    state: { ...NO_WINDOW, ...over.state },
  };
  return { ctx, sent, opened, cleared: () => cleared, feedback: () => feedback };
}

const sub = (item: Item | undefined): Item[] => (item?.submenu ?? []) as Item[];
const top = (menu: Item[], label: string) =>
  menu.find((m) => m.label === label || m.role === label);
const find = (menu: Item[], label: string): Item | undefined => {
  for (const item of menu) {
    if (item.label === label) return item;
    const inner = find(sub(item), label);
    if (inner) return inner;
  }
  return undefined;
};
const all = (menu: Item[]): Item[] => menu.flatMap((m) => [m, ...all(sub(m))]);
const click = (item: Item | undefined) => {
  (item?.click as (() => void) | undefined)?.();
};

describe('the menu bar', () => {
  it('on macOS has the app menu, the Window menu, and no Settings', () => {
    const menu = menuTemplate(context().ctx);
    expect(menu.map((m) => m.label ?? m.role)).toEqual([
      'gg-eval',
      'File',
      'Edit',
      'View',
      'Run',
      'windowMenu',
      'help',
    ]);
    const app = sub(menu[0]);
    expect(app.map((i) => i.role ?? i.type)).toEqual([
      'about',
      'separator',
      'services',
      'separator',
      'hide',
      'hideOthers',
      'unhide',
      'separator',
      'quit',
    ]);
    expect(find(menu, 'About gg-eval')?.role).toBe('about');
    expect(all(menu).some((i) => /settings|preferences/i.test(i.label ?? ''))).toBe(false);
  });

  it.each(['win32', 'linux'] as const)('on %s has Quit in File and About in Help', (platform) => {
    const menu = menuTemplate(context({ platform }).ctx);
    expect(menu.map((m) => m.label ?? m.role)).toEqual(['File', 'Edit', 'View', 'Run', 'help']);
    expect(sub(top(menu, 'File')).some((i) => i.role === 'quit')).toBe(true);
    expect(sub(top(menu, 'help')).some((i) => i.role === 'about')).toBe(true);
    expect(find(menu, 'Clear Recent')).toBeDefined();
  });

  it.each(['darwin', 'win32', 'linux'] as const)(
    'on %s gives text fields the usual editing keys',
    (platform) => {
      const roles = sub(top(menuTemplate(context({ platform }).ctx), 'Edit')).map((i) => i.role);
      for (const role of ['undo', 'redo', 'cut', 'copy', 'paste', 'selectAll'] as const)
        expect(roles).toContain(role);
    },
  );

  it.each(['darwin', 'win32', 'linux'] as const)('on %s uses each shortcut once', (platform) => {
    const keys = all(menuTemplate(context({ platform }).ctx))
      .filter((i) => i.visible !== false && typeof i.accelerator === 'string')
      .map((i) => i.accelerator);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it('opens the folder dialog and recent folders in the window', () => {
    const { ctx, sent } = context();
    const menu = menuTemplate(ctx);
    const open = find(menu, 'Open Folder…');
    expect(open?.accelerator).toBe('CmdOrCtrl+O');
    click(open);
    const recent = sub(find(menu, 'Open Recent'));
    expect(recent.map((i) => i.label ?? i.type)).toEqual([
      'agents',
      'other',
      'separator',
      'Clear Menu',
    ]);
    click(recent[1]);
    expect(sent).toEqual([
      { command: 'open-folder' },
      { command: 'open-recent', folder: '/Users/a/other' },
    ]);
  });

  it('closes the folder that is open, back to the first screen', () => {
    const { ctx, sent } = context({ state: { folder: '/Users/a/agents' } });
    const close = find(menuTemplate(ctx), 'Close Folder');
    expect(close?.enabled).toBe(true);
    click(close);
    expect(sent).toEqual([{ command: 'close-folder' }]);
    expect(find(menuTemplate(context().ctx), 'Close Folder')?.enabled).toBe(false);
  });

  it('clears the recent folders unless only the open one is left', () => {
    const some = context({ state: { folder: '/Users/a/agents' } });
    const clear = find(menuTemplate(some.ctx), 'Clear Menu');
    expect(clear?.enabled).toBe(true);
    click(clear);
    expect(some.cleared()).toBe(1);

    const left = context({ recent: ['/Users/a/agents'], state: { folder: '/Users/a/agents' } });
    expect(find(menuTemplate(left.ctx), 'Clear Menu')?.enabled).toBe(false);
    const none = context({ recent: [] });
    expect(sub(find(menuTemplate(none.ctx), 'Open Recent')).map((i) => i.label)).toEqual([
      'Clear Menu',
    ]);
  });

  it('checks the section and theme the window shows, and goes to them with Cmd/Ctrl+1 to 4', () => {
    const { ctx, sent } = context({ state: { section: 'agents', theme: 'dark' } });
    const menu = menuTemplate(ctx);
    const view = sub(top(menu, 'View'));
    const sections = view.slice(0, 4);
    expect(sections.map((i) => [i.label, i.type, i.checked, i.accelerator])).toEqual([
      ['Run', 'radio', false, 'CmdOrCtrl+1'],
      ['Evals', 'radio', false, 'CmdOrCtrl+2'],
      ['Agents', 'radio', true, 'CmdOrCtrl+3'],
      ['Results', 'radio', false, 'CmdOrCtrl+4'],
    ]);
    const themes = sub(find(menu, 'Theme'));
    expect(themes.map((i) => [i.label, i.type, i.checked])).toEqual([
      ['Light', 'radio', false],
      ['Dark', 'radio', true],
      ['Match System', 'radio', false],
    ]);
    for (const item of [...sections, ...themes]) click(item);
    expect(sent.map((c) => c.command)).toEqual([
      'show-run',
      'show-evals',
      'show-agents',
      'show-results',
      'theme-light',
      'theme-dark',
      'theme-system',
    ]);
  });

  it('has zoom and full screen, and Reload and Developer Tools only in development', () => {
    const roles = (packaged: boolean) =>
      sub(top(menuTemplate(context({ packaged }).ctx), 'View')).map((i) => i.role);
    for (const role of ['resetZoom', 'zoomIn', 'zoomOut', 'togglefullscreen'] as const)
      expect(roles(true)).toContain(role);
    expect(roles(true)).not.toContain('toggleDevTools');
    expect(roles(true)).not.toContain('reload');
    expect(roles(false)).toContain('toggleDevTools');
    expect(roles(false)).toContain('reload');
  });

  it('enables Start and Cancel only when the window says they can be used', () => {
    const items = (state: Partial<WindowState>) => {
      const { ctx, sent } = context({ state });
      const run = sub(top(menuTemplate(ctx), 'Run'));
      for (const item of run) click(item);
      return { run: run.map((i) => [i.label, i.accelerator, i.enabled]), sent };
    };
    expect(items({}).run).toEqual([
      ['Start', 'CmdOrCtrl+Enter', false],
      ['Cancel', 'CmdOrCtrl+.', false],
    ]);
    const both = items({ canStart: true, canCancel: true });
    expect(both.run.map((r) => r[2])).toEqual([true, true]);
    expect(both.sent).toEqual([{ command: 'start-run' }, { command: 'cancel-run' }]);
  });

  it('opens only the fixed GitHub pages, and the Evals screen for the licenses', () => {
    const { ctx, sent, opened, feedback } = context();
    const help = sub(top(menuTemplate(ctx), 'help'));
    for (const item of help) click(item);
    expect(opened).toEqual([LINKS.repo]);
    expect(feedback()).toBe(1);
    for (const url of opened)
      expect(url.startsWith('https://github.com/corridor/gg-evals')).toBe(true);
    expect(sent).toEqual([{ command: 'show-evals' }]);
  });
});

describe('the Dock menu', () => {
  it('lists the recent folders, then Open Folder', () => {
    const { ctx, sent } = context();
    const dock = dockTemplate(ctx);
    expect(dock.map((i) => i.label ?? i.type)).toEqual([
      'agents',
      'other',
      'separator',
      'Open Folder…',
    ]);
    click(dock[0]);
    click(dock[3]);
    expect(sent).toEqual([
      { command: 'open-recent', folder: '/Users/a/agents' },
      { command: 'open-folder' },
    ]);
    expect(dockTemplate(context({ recent: [] }).ctx).map((i) => i.label)).toEqual(['Open Folder…']);
  });
});

describe('names', () => {
  it('names folders that share a name by their paths', () => {
    expect(recentLabels(['/a/agents', '/b/agents', '/c/other'])).toEqual([
      '/a/agents',
      '/b/agents',
      'other',
    ]);
  });

  it('shows an ampersand in a folder name as itself, not as a shortcut letter', () => {
    expect(recentLabels(['/a/R&D', '/b/x'])).toEqual(['R&&D', 'x']);
    expect(recentLabels(['/a/R&D', '/b/R&D'])).toEqual(['/a/R&&D', '/b/R&&D']);
  });

  it('titles the window with the open folder', () => {
    expect(windowTitle(null)).toBe('gg-eval');
    expect(windowTitle('/Users/a/my-agents')).toBe('my-agents — gg-eval');
  });
});
