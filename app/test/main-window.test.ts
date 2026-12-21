// The main process's window and quit handling, against a stand-in for Electron that keeps Electron's order of events.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { MenuItemConstructorOptions } from 'electron';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { IpcContext } from '../src/main/ipc';
import type { WindowState } from '../src/shared/window';

type Listener = (...args: unknown[]) => void;
type Item = MenuItemConstructorOptions;

class Emitter {
  listeners = new Map<string, Listener[]>();
  on(name: string, fn: Listener) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), fn]);
    return this;
  }
  once(name: string, fn: Listener) {
    return this.on(name, fn);
  }
  emit(name: string, ...args: unknown[]) {
    for (const fn of this.listeners.get(name) ?? []) fn(...args);
  }
}

function event() {
  const e = {
    prevented: false,
    preventDefault: () => {
      e.prevented = true;
    },
  };
  return e;
}

interface FakeWindow extends Emitter {
  close(): boolean;
}

interface Box {
  options: { buttons: string[] };
  answer: (response: number) => void;
}

const h = vi.hoisted(() => ({
  userData: '',
  windows: [] as FakeWindow[],
  boxes: [] as Box[],
  /** Answers given at once, in order; when empty, a box waits for `answer`. */
  answers: [] as number[],
  running: false,
  /** Whether a stop ends the run within the wait; when false the run outlives it. */
  stops: true,
  quits: 0,
  sent: [] as unknown[],
  menus: [] as Item[][],
  ctx: null as IpcContext | null,
  /** What the main process did with gg-login. */
  ggLogin: [] as string[],
  ggLoginChange: null as ((service: unknown) => void) | null,
  app: null as unknown as (Emitter & { quit(): void; quitting: boolean }) | null,
}));

vi.mock('electron-squirrel-startup', () => ({ default: false }));
vi.mock('../src/main/ipc', () => ({
  registerIpc: (ctx: IpcContext) => {
    h.ctx = ctx;
  },
  killAll: () => undefined,
  stopAll: () => undefined,
  openHttps: () => Promise.resolve(),
  runGoing: () => h.running,
  stopRun: () => {
    if (h.stops) h.running = false;
    return Promise.resolve();
  },
}));

// gg-login's own tests are in gg-login.test.ts; here it only matters when the app starts and stops it.
vi.mock('../src/main/gg-login', () => ({
  GgLoginSupervisor: class {
    constructor(options: { onChange: (service: unknown) => void }) {
      h.ggLoginChange = options.onChange;
    }
    ensure() {
      h.ggLogin.push('ensure');
      return Promise.resolve();
    }
    stop() {
      h.ggLogin.push('stop');
    }
  },
  childOf: () => undefined,
  ggLoginEnv: () => ({}),
  ggLoginPort: () => 5180,
  ggLoginScript: () => '/nowhere/gg-login.mjs',
}));

vi.mock('electron', () => {
  class App extends Emitter {
    quitting = false;
    isPackaged = false;
    dock = { setMenu() {}, setIcon() {} };
    enableSandbox() {}
    setName() {}
    requestSingleInstanceLock() {
      return true;
    }
    exit() {}
    getPath() {
      return h.userData;
    }
    getAppPath() {
      return process.cwd();
    }
    setAboutPanelOptions() {}
    getVersion() {
      return '0.1.0';
    }
    whenReady() {
      return Promise.resolve();
    }
    isReady() {
      return true;
    }
    // As Electron: before-quit, then each window's close, then will-quit.
    quit() {
      const e = event();
      this.emit('before-quit', e);
      if (e.prevented) return;
      this.quitting = true;
      for (const w of [...h.windows]) {
        if (!w.close()) {
          this.quitting = false;
          return;
        }
      }
      this.emit('will-quit', event());
      h.quits++;
    }
  }
  const app = new App();
  h.app = app;
  class BrowserWindow extends Emitter {
    static getAllWindows = () => h.windows;
    static getFocusedWindow = () => h.windows[0] ?? null;
    webContents = Object.assign(new Emitter(), {
      send: (_channel: string, payload: unknown) => h.sent.push(payload),
      isDestroyed: () => false,
    });
    constructor() {
      super();
      h.windows.push(this);
    }
    show() {}
    maximize() {}
    isMinimized() {
      return false;
    }
    restore() {}
    focus() {}
    getNormalBounds() {
      return { x: 0, y: 0, width: 1100, height: 760 };
    }
    isMaximized() {
      return false;
    }
    setBackgroundColor() {}
    setTitle() {}
    loadURL() {
      return Promise.resolve();
    }
    loadFile() {
      return Promise.resolve();
    }
    close() {
      const e = event();
      this.emit('close', e);
      if (e.prevented) return false;
      h.windows = h.windows.filter((w) => w !== this);
      this.emit('closed');
      if (h.windows.length === 0 && !app.quitting) app.emit('window-all-closed');
      return true;
    }
  }
  const area = { x: 0, y: 0, width: 1512, height: 920 };
  return {
    app,
    BrowserWindow,
    dialog: {
      showMessageBox: (...args: unknown[]) => {
        const options = (args.length === 2 ? args[1] : args[0]) as Box['options'];
        return new Promise((resolve) => {
          const box = { options, answer: (response: number) => resolve({ response }) };
          h.boxes.push(box);
          const now = h.answers.shift();
          if (now !== undefined) box.answer(now);
        });
      },
    },
    Menu: {
      buildFromTemplate: (template: Item[]) => template,
      setApplicationMenu: (menu: Item[]) => h.menus.push(menu),
    },
    nativeTheme: { themeSource: 'system', shouldUseDarkColors: false },
    screen: {
      getPrimaryDisplay: () => ({ id: 1, workArea: area }),
      getAllDisplays: () => [{ id: 1, workArea: area }],
    },
    session: {
      defaultSession: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {} },
    },
  };
});

const settle = () => new Promise((r) => setTimeout(r, 10));
const realPlatform = process.platform;
const shows: WindowState = {
  canStart: false,
  canCancel: false,
  theme: 'system',
  section: 'run',
  folder: null,
};

async function boot(platform: NodeJS.Platform, recent: string[] = []) {
  vi.resetModules();
  // The stand-in for Electron is made once; each start of the main process gets it fresh.
  if (h.app) {
    h.app.listeners = new Map();
    h.app.quitting = false;
  }
  h.userData = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-main-'));
  fs.writeFileSync(path.join(h.userData, 'settings.json'), JSON.stringify({ recentRepos: recent }));
  Object.assign(h, { windows: [], boxes: [], answers: [], sent: [], menus: [] });
  Object.assign(h, { running: false, stops: true, quits: 0, ggLogin: [] });
  Object.defineProperty(process, 'platform', { value: platform });
  Object.assign(globalThis, {
    MAIN_WINDOW_VITE_DEV_SERVER_URL: undefined,
    MAIN_WINDOW_VITE_NAME: 'main_window',
  });
  await import('../src/main/index');
  await settle();
}

const sub = (item: Item | undefined): Item[] => (item?.submenu ?? []) as Item[];
const openRecent = () =>
  sub(sub(h.menus.at(-1)?.find((m) => m.label === 'File')).find((i) => i.label === 'Open Recent'));
const click = (item: Item | undefined) => {
  (item?.click as (() => void) | undefined)?.();
};
const window = () => {
  const w = h.windows[0];
  if (!w) throw new Error('no window');
  return w;
};

afterEach(() => {
  Object.defineProperty(process, 'platform', { value: realPlatform });
});

describe('closing or quitting while an eval runs', () => {
  it.each(['darwin', 'win32'] as const)(
    'on %s asks once, even when the run outlives the wait to stop it',
    async (platform) => {
      await boot(platform);
      h.running = true;
      h.stops = false;
      h.answers = [0, 0, 0];
      window().close();
      await settle();
      expect(h.boxes.map((b) => b.options.buttons[0])).toEqual(['Stop and Close']);
      expect(h.windows).toHaveLength(0);
      // On Windows the last window closing quits the app.
      expect(h.quits).toBe(platform === 'win32' ? 1 : 0);
    },
  );

  it('asks once for a quit, even when the run outlives the wait', async () => {
    await boot('darwin');
    h.running = true;
    h.stops = false;
    h.answers = [0, 0];
    h.app?.quit();
    await settle();
    expect(h.boxes).toHaveLength(1);
    expect(h.quits).toBe(1);
  });

  it('quits after Stop and Close when a quit came while the question was up', async () => {
    await boot('darwin');
    h.running = true;
    window().close();
    await settle();
    h.app?.quit();
    await settle();
    h.boxes[0]?.answer(0);
    await settle();
    expect(h.boxes).toHaveLength(1);
    expect(h.windows).toHaveLength(0);
    expect(h.quits).toBe(1);
  });

  it('neither closes nor quits after Keep Running, and asks again the next time', async () => {
    await boot('darwin');
    h.running = true;
    window().close();
    await settle();
    h.app?.quit();
    await settle();
    h.boxes[0]?.answer(1);
    await settle();
    expect(h.windows).toHaveLength(1);
    expect(h.quits).toBe(0);
    h.answers = [1];
    window().close();
    await settle();
    expect(h.boxes).toHaveLength(2);
  });

  it('asks again in a new window after a run was stopped in an earlier one', async () => {
    await boot('darwin');
    h.running = true;
    h.answers = [0];
    window().close();
    await settle();
    h.app?.emit('activate');
    h.running = true;
    h.answers = [1];
    window().close();
    await settle();
    expect(h.boxes).toHaveLength(2);
    expect(h.windows).toHaveLength(1);
  });
});

describe('commands for a window', () => {
  it('drops a command waiting for a window that closed before its page was ready', async () => {
    await boot('darwin');
    window().close();
    click(
      sub(h.menus.at(-1)?.find((m) => m.label === 'File')).find((i) => i.label === 'Open Folder…'),
    );
    expect(h.windows).toHaveLength(1);
    window().close();
    h.app?.emit('activate');
    h.ctx?.onWindowState?.(shows);
    expect(h.sent).toEqual([]);
  });
});

describe('Open Recent', () => {
  it('drops a folder that is gone when the app comes back to the front, or when it is chosen', async () => {
    const base = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-recent-'));
    const [a, b, c] = ['a', 'b', 'c'].map((n) => path.join(base, n)) as [string, string, string];
    for (const f of [a, b, c]) fs.mkdirSync(f);
    await boot('darwin', [a, b, c]);
    h.ctx?.onWindowState?.(shows);
    expect(openRecent().map((i) => i.label)).toEqual(['a', 'b', 'c', undefined, 'Clear Menu']);

    fs.rmSync(b, { recursive: true });
    h.app?.emit('browser-window-focus');
    expect(openRecent().map((i) => i.label)).toEqual(['a', 'c', undefined, 'Clear Menu']);

    fs.rmSync(c, { recursive: true });
    const stale = openRecent();
    click(stale.find((i) => i.label === 'c'));
    expect(openRecent().map((i) => i.label)).toEqual(['a', undefined, 'Clear Menu']);
    // The window is still told, so it can say the folder is gone.
    expect(h.sent).toContainEqual({ command: 'open-recent', folder: c });
  });
});

describe('gg-login', () => {
  it('is looked after from launch, its state goes to the window, and it is stopped on quit', async () => {
    await boot('darwin');
    expect(h.ggLogin).toEqual(['ensure']);
    const failed = { state: 'failed', reason: 'It stopped 6 times in a row.', output: [] };
    h.ggLoginChange?.(failed);
    expect(h.sent).toContainEqual(failed);
    h.app?.quit();
    await settle();
    expect(h.ggLogin).toEqual(['ensure', 'stop']);
  });
});
