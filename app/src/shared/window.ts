// What the menu bar and the window tell each other. Both sides check every message with these.

export const SECTIONS = ['run', 'evals', 'agents', 'results'] as const;
export type SectionName = (typeof SECTIONS)[number];

export const THEMES = ['light', 'dark', 'system'] as const;
export type ThemeName = (typeof THEMES)[number];

/** What the main process asks the window to do, from the menu bar, the dock menu or the window itself. */
export const COMMANDS = [
  'open-folder',
  'open-recent',
  'recent-changed',
  'close-folder',
  'show-run',
  'show-evals',
  'show-agents',
  'show-results',
  'theme-light',
  'theme-dark',
  'theme-system',
  'start-run',
  'cancel-run',
  'full-screen-on',
  'full-screen-off',
] as const;
export type CommandName = (typeof COMMANDS)[number];

/** `folder` comes only with `open-recent`, and is one of the folders the person chose before. */
export type WindowCommand =
  | { command: Exclude<CommandName, 'open-recent'> }
  | { command: 'open-recent'; folder: string };

/** What the window reports, so the menus can show it. */
export interface WindowState {
  canStart: boolean;
  canCancel: boolean;
  theme: ThemeName;
  section: SectionName;
  /** The repository open in the window. */
  folder: string | null;
}

export const NO_WINDOW: WindowState = {
  canStart: false,
  canCancel: false,
  theme: 'system',
  section: 'run',
  folder: null,
};

const MAX_PATH = 4096;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

const hasOnly = (v: Record<string, unknown>, keys: string[]) =>
  Object.keys(v).every((k) => keys.includes(k));

const isFolder = (v: unknown): v is string =>
  typeof v === 'string' && v.length > 0 && v.length <= MAX_PATH;

export function parseCommand(value: unknown): WindowCommand | null {
  if (!isRecord(value)) return null;
  const { command } = value;
  if (!(COMMANDS as readonly unknown[]).includes(command)) return null;
  if (command === 'open-recent') {
    return hasOnly(value, ['command', 'folder']) && isFolder(value.folder)
      ? { command, folder: value.folder }
      : null;
  }
  return hasOnly(value, ['command'])
    ? { command: command as Exclude<CommandName, 'open-recent'> }
    : null;
}

export function parseWindowState(value: unknown): WindowState | null {
  if (!isRecord(value)) return null;
  const keys = ['canStart', 'canCancel', 'theme', 'section', 'folder'];
  if (!hasOnly(value, keys) || !keys.every((k) => k in value)) return null;
  const { canStart, canCancel, theme, section, folder } = value;
  if (typeof canStart !== 'boolean' || typeof canCancel !== 'boolean') return null;
  if (!(THEMES as readonly unknown[]).includes(theme)) return null;
  if (!(SECTIONS as readonly unknown[]).includes(section)) return null;
  if (folder !== null && !isFolder(folder)) return null;
  return {
    canStart,
    canCancel,
    theme: theme as ThemeName,
    section: section as SectionName,
    folder,
  };
}
