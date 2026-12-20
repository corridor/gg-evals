export type ThemeChoice = 'light' | 'system' | 'dark';

const KEY = 'gg-eval.theme';
const systemDark = window.matchMedia?.('(prefers-color-scheme: dark)');

export function savedTheme(): ThemeChoice {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === 'light' || saved === 'dark' ? saved : 'system';
  } catch {
    return 'system';
  }
}

let choice: ThemeChoice = savedTheme();
const listeners = new Set<() => void>();

export const currentTheme = (): ThemeChoice => choice;

/** Calls `listener` when the theme is chosen, from the sidebar or the menu bar. Returns a function that stops it. */
export function onThemeChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

// Both palettes are in CSS, under [data-theme].
function apply(): void {
  const dark = choice === 'dark' || (choice === 'system' && systemDark?.matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}

export function chooseTheme(next: ThemeChoice): void {
  choice = next;
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // The choice still holds until the window closes.
  }
  apply();
  for (const listener of listeners) listener();
}

export function startTheme(): void {
  apply();
  systemDark?.addEventListener('change', apply);
}
