import path from 'node:path';
import type { MenuItemConstructorOptions } from 'electron';
import type { SectionName, ThemeName, WindowCommand, WindowState } from '../shared/window';

/** The only pages the menus open, in the browser. */
export const LINKS = {
  repo: 'https://github.com/corridor/gg-evals',
  newIssue: 'https://github.com/corridor/gg-evals/issues/new',
} as const;

export interface MenuContext {
  platform: NodeJS.Platform;
  packaged: boolean;
  state: WindowState;
  /** The repositories chosen before, most recent first. */
  recent: string[];
  send: (command: WindowCommand) => void;
  openLink: (url: string) => void;
  sendFeedback: () => void;
  clearRecent: () => void;
}

type Item = MenuItemConstructorOptions;

const SECTION_ITEMS: { section: SectionName; label: string }[] = [
  { section: 'run', label: 'Run' },
  { section: 'evals', label: 'Evals' },
  { section: 'agents', label: 'Agents' },
  { section: 'results', label: 'Results' },
];

const THEME_ITEMS: { theme: ThemeName; label: string }[] = [
  { theme: 'light', label: 'Light' },
  { theme: 'dark', label: 'Dark' },
  { theme: 'system', label: 'Match System' },
];

const separator: Item = { type: 'separator' };

/**
 * Each folder by its name, or by its whole path where two share a name. A menu reads `&` as marking the next letter as
 * its shortcut (Electron's macOS menus too), so it is doubled to show as itself.
 */
export function recentLabels(recent: string[]): string[] {
  const names = recent.map((p) => path.basename(p) || p);
  return names
    .map((name, i) => (names.filter((n) => n === name).length > 1 ? (recent[i] ?? name) : name))
    .map((label) => label.replaceAll('&', '&&'));
}

function recentItems(ctx: MenuContext): Item[] {
  const labels = recentLabels(ctx.recent);
  return ctx.recent.map((folder, i) => ({
    label: labels[i] ?? folder,
    click: () => {
      ctx.send({ command: 'open-recent', folder });
    },
  }));
}

export function menuTemplate(ctx: MenuContext): Item[] {
  const mac = ctx.platform === 'darwin';
  const { state, send } = ctx;
  const onlyOpen = ctx.recent.length === 1 && ctx.recent[0] === state.folder;

  const appMenu: Item = {
    label: 'gg-eval',
    submenu: [
      { role: 'about', label: 'About gg-eval' },
      separator,
      { role: 'services' },
      separator,
      { role: 'hide', label: 'Hide gg-eval' },
      { role: 'hideOthers' },
      { role: 'unhide' },
      separator,
      { role: 'quit', label: 'Quit gg-eval' },
    ],
  };

  const file: Item = {
    label: 'File',
    submenu: [
      {
        label: 'Open Folder…',
        accelerator: 'CmdOrCtrl+O',
        click: () => {
          send({ command: 'open-folder' });
        },
      },
      {
        label: 'Open Recent',
        submenu: [
          ...recentItems(ctx),
          ...(ctx.recent.length > 0 ? [separator] : []),
          {
            label: mac ? 'Clear Menu' : 'Clear Recent',
            enabled: ctx.recent.length > 0 && !onlyOpen,
            click: ctx.clearRecent,
          },
        ],
      },
      {
        label: 'Close Folder',
        enabled: state.folder !== null,
        click: () => {
          send({ command: 'close-folder' });
        },
      },
      separator,
      { role: 'close', label: 'Close Window' },
      ...(mac ? [] : [separator, { role: 'quit' } as Item]),
    ],
  };

  const edit: Item = {
    label: 'Edit',
    submenu: mac
      ? [
          { role: 'undo' },
          { role: 'redo' },
          separator,
          { role: 'cut' },
          { role: 'copy' },
          { role: 'paste' },
          { role: 'pasteAndMatchStyle' },
          { role: 'delete' },
          { role: 'selectAll' },
        ]
      : [
          { role: 'undo' },
          { role: 'redo' },
          separator,
          { role: 'cut' },
          { role: 'copy' },
          { role: 'paste' },
          { role: 'delete' },
          separator,
          { role: 'selectAll' },
        ],
  };

  const view: Item = {
    label: 'View',
    submenu: [
      ...SECTION_ITEMS.map(
        ({ section, label }, i): Item => ({
          label,
          type: 'radio',
          checked: state.section === section,
          accelerator: `CmdOrCtrl+${String(i + 1)}`,
          click: () => {
            send({ command: `show-${section}` });
          },
        }),
      ),
      separator,
      {
        label: 'Theme',
        submenu: THEME_ITEMS.map(
          ({ theme, label }): Item => ({
            label,
            type: 'radio',
            checked: state.theme === theme,
            click: () => {
              send({ command: `theme-${theme}` });
            },
          }),
        ),
      },
      separator,
      { role: 'resetZoom' },
      { role: 'zoomIn' },
      // Cmd/Ctrl and the = key, as well as Plus, which needs Shift on most keyboards.
      { role: 'zoomIn', accelerator: 'CmdOrCtrl+=', visible: false },
      { role: 'zoomOut' },
      separator,
      { role: 'togglefullscreen' },
      ...(ctx.packaged
        ? []
        : [
            separator,
            { role: 'reload' } as Item,
            { role: 'forceReload' } as Item,
            { role: 'toggleDevTools' } as Item,
          ]),
    ],
  };

  const run: Item = {
    label: 'Run',
    submenu: [
      {
        label: 'Start',
        accelerator: 'CmdOrCtrl+Enter',
        enabled: state.canStart,
        click: () => {
          send({ command: 'start-run' });
        },
      },
      {
        label: 'Cancel',
        accelerator: 'CmdOrCtrl+.',
        enabled: state.canCancel,
        click: () => {
          send({ command: 'cancel-run' });
        },
      },
    ],
  };

  const help: Item = {
    role: 'help',
    submenu: [
      {
        label: 'gg-eval on GitHub',
        click: () => {
          ctx.openLink(LINKS.repo);
        },
      },
      {
        label: 'Send Feedback…',
        click: ctx.sendFeedback,
      },
      separator,
      {
        label: 'Eval Licenses',
        click: () => {
          send({ command: 'show-evals' });
        },
      },
      ...(mac ? [] : [separator, { role: 'about', label: 'About gg-eval' } as Item]),
    ],
  };

  return [
    ...(mac ? [appMenu] : []),
    file,
    edit,
    view,
    run,
    ...(mac ? [{ role: 'windowMenu' } as Item] : []),
    help,
  ];
}

/** The Dock's menu on macOS: the recent repositories, then Open Folder. */
export function dockTemplate(ctx: MenuContext): Item[] {
  const recent = recentItems(ctx);
  return [
    ...recent,
    ...(recent.length > 0 ? [separator] : []),
    {
      label: 'Open Folder…',
      click: () => {
        ctx.send({ command: 'open-folder' });
      },
    },
  ];
}

/** The window's title: the repository open in it, then the app. */
export function windowTitle(folder: string | null): string {
  return folder === null ? 'gg-eval' : `${path.basename(folder) || folder} — gg-eval`;
}
