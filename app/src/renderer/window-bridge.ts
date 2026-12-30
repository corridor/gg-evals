import { useEffect, useRef, useSyncExternalStore } from 'react';
import type { SectionName, WindowCommand, WindowState } from '../shared/window';
import { chooseTheme, currentTheme, onThemeChange } from './theme';
import { api } from './ui';
import './styles/window.css';

// On macOS the main process loads the page with ?titlebar=inset: the traffic lights sit over the sidebar's top.
if (
  typeof location !== 'undefined' &&
  new URLSearchParams(location.search).get('titlebar') === 'inset'
) {
  document.documentElement.dataset.titlebar = 'inset';
}

export interface MenuHandlers {
  openFolder: () => void;
  openRecent: (folder: string) => void;
  recentChanged: () => void;
  closeFolder: () => void;
  show: (section: SectionName) => void;
  start: () => void;
  cancel: () => void;
}

// A popover keeps what is typed in it until a row is chosen, so Start waits, as Cmd/Ctrl+Enter does there.
const inPopover = () => document.activeElement?.closest('[popover]') != null;

function obey(c: WindowCommand, h: MenuHandlers): void {
  switch (c.command) {
    case 'open-folder':
      h.openFolder();
      return;
    case 'open-recent':
      h.openRecent(c.folder);
      return;
    case 'recent-changed':
      h.recentChanged();
      return;
    case 'close-folder':
      h.closeFolder();
      return;
    case 'show-run':
    case 'show-evals':
    case 'show-agents':
    case 'show-results':
      h.show(c.command.slice('show-'.length) as SectionName);
      return;
    case 'theme-light':
    case 'theme-dark':
    case 'theme-system':
      chooseTheme(
        c.command === 'theme-light' ? 'light' : c.command === 'theme-dark' ? 'dark' : 'system',
      );
      return;
    case 'start-run':
      if (!inPopover()) h.start();
      return;
    case 'cancel-run':
      h.cancel();
      return;
    case 'full-screen-on':
      document.documentElement.dataset.fullScreen = 'true';
      return;
    case 'full-screen-off':
      delete document.documentElement.dataset.fullScreen;
      return;
  }
}

/** Does what the menu bar asks, and tells it what the window shows so its items are checked and enabled to match. */
export function useWindowBridge(state: Omit<WindowState, 'theme'>, handlers: MenuHandlers): void {
  const latest = useRef(handlers);
  latest.current = handlers;
  // Listening first: the main process holds commands until the window first says what it shows.
  useEffect(
    () =>
      api.onCommand((command) => {
        obey(command, latest.current);
      }),
    [],
  );
  const theme = useSyncExternalStore(onThemeChange, currentTheme, currentTheme);
  const { canStart, canCancel, section, folder } = state;
  useEffect(() => {
    void api.windowState({ canStart, canCancel, theme, section, folder });
  }, [canStart, canCancel, theme, section, folder]);
}
