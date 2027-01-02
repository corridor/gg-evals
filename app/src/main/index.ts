import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  app,
  BrowserWindow,
  dialog,
  type IpcMainInvokeEvent,
  Menu,
  type MessageBoxOptions,
  nativeTheme,
  safeStorage,
  screen,
  session,
} from 'electron';
import squirrelEvent from 'electron-squirrel-startup';
import { CHANNELS } from '../shared/channels';
import { NO_WINDOW, type WindowCommand, type WindowState } from '../shared/window';
import { withKeys } from './connect-ipc';
import { Connections, type Sent, systemSafe } from './connections';
import { resolveEngine } from './engine-command';
import { feedbackUrl } from './feedback';
import { killAll, openHttps, registerIpc, runGoing, stopAll, stopRun } from './ipc';
import { dockTemplate, LINKS, type MenuContext, menuTemplate, windowTitle } from './menu';
import { RepoStore } from './repos';
import { addLoginEnv, readLoginEnv } from './shell-env';
import { placeWindow, readSaved, type Saved, SIZE, writeSaved } from './window-place';

const mac = process.platform === 'darwin';

app.enableSandbox();
app.setName('gg-eval');

// The Windows installer runs the app to add or remove its shortcuts; that run quits at once.
if (squirrelEvent) app.exit(0);
else if (!app.requestSingleInstanceLock()) app.exit(0);

const devServer = MAIN_WINDOW_VITE_DEV_SERVER_URL as string | undefined;
const indexFile = path.join(__dirname, `../renderer/${MAIN_WINDOW_VITE_NAME}/index.html`);
// The packaged app carries it as a resource; in development it is the source in assets/.
const iconFile = app.isPackaged
  ? path.join(process.resourcesPath, 'icon.png')
  : path.join(app.getAppPath(), 'assets', 'icon', 'icon.png');
// The page's background (--page) in each theme, so the window doesn't flash another colour before it draws.
const PAGE = { light: '#f9fafb', dark: '#181c22' };

let mainWindow: BrowserWindow | null = null;
let repos: RepoStore | null = null;
const savedFile = path.join(app.getPath('userData'), 'window.json');
let saved: Saved = readSaved(savedFile);
nativeTheme.themeSource = saved.theme;
let windowState: WindowState = { ...NO_WINDOW, theme: saved.theme };
// The page listens for commands once it has said what it shows; until then they wait here.
let listening = false;
let waiting: WindowCommand[] = [];
let quitting = false;
let asking = false;
// Once the person chooses to stop the run, the close or quit goes on even if the run is slow to end.
let stopChosen = false;
// A quit that came while the close question was up, done once the window has closed.
let quitWaiting = false;

function isAppPage(url: string): boolean {
  try {
    const u = new URL(url);
    if (devServer) return u.origin === new URL(devServer).origin;
    return u.protocol === 'file:' && path.normalize(fileURLToPath(u)) === path.normalize(indexFile);
  } catch {
    return false;
  }
}

function trusted(event: IpcMainInvokeEvent): boolean {
  const frame = event.senderFrame;
  return (
    mainWindow !== null &&
    event.sender === mainWindow.webContents &&
    frame !== null &&
    frame === event.sender.mainFrame &&
    isAppPage(frame.url)
  );
}

function isExecutable(file: string): boolean {
  try {
    fs.accessSync(file, fs.constants.X_OK);
    return fs.statSync(file).isFile();
  } catch {
    return false;
  }
}

// Every page this app makes stays on its own content: no navigation, no new windows, no webviews.
app.on('web-contents-created', (_event, contents) => {
  contents.on('will-navigate', (e) => {
    e.preventDefault();
  });
  contents.on('will-redirect', (e) => {
    e.preventDefault();
  });
  // A frame inside the page, as the preview of a shared result is, stays on the page it was given: a link in it opens
  // nothing, here or outside.
  contents.on('will-frame-navigate', (e) => {
    if (!e.isMainFrame && e.url !== 'about:srcdoc') e.preventDefault();
  });
  contents.on('will-attach-webview', (e) => {
    e.preventDefault();
  });
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
});

const pageColour = () => (nativeTheme.shouldUseDarkColors ? PAGE.dark : PAGE.light);

function save(next: Partial<Saved>): void {
  saved = { ...saved, ...next };
  writeSaved(savedFile, saved);
}

/** Work areas of the screens, the main one first. */
function screens() {
  const main = screen.getPrimaryDisplay();
  return [main, ...screen.getAllDisplays().filter((d) => d.id !== main.id)].map((d) => d.workArea);
}

/** Sends a command to the window, opening one first if there is none. */
function send(command: WindowCommand): void {
  // A folder gone since the menu was made comes off it; the window says so when it hears of it.
  if (command.command === 'open-recent' && repos?.allowed(command.folder) === null) updateMenus();
  if (mainWindow === null) createWindow();
  else if (mainWindow.isMinimized()) mainWindow.restore();
  if (mainWindow && listening) mainWindow.webContents.send(CHANNELS.onCommand, command);
  else waiting.push(command);
}

function tell(command: WindowCommand): void {
  if (mainWindow && listening) mainWindow.webContents.send(CHANNELS.onCommand, command);
}

function sendFeedback(): void {
  const { platform, arch } = process;
  // Electron's own, as os.release() is the kernel's on macOS.
  const release = process.getSystemVersion();
  void openHttps(feedbackUrl({ version: app.getVersion(), platform, release, arch }));
}

function menuContext(): MenuContext {
  return {
    platform: process.platform,
    packaged: app.isPackaged,
    state: windowState,
    recent: repos?.list() ?? [],
    send,
    openLink: (url) => void openHttps(url),
    sendFeedback,
    clearRecent: () => {
      repos?.clear(windowState.folder);
      updateMenus();
      tell({ command: 'recent-changed' });
    },
  };
}

function updateMenus(): void {
  const ctx = menuContext();
  Menu.setApplicationMenu(Menu.buildFromTemplate(menuTemplate(ctx)));
  if (mac) app.dock?.setMenu(Menu.buildFromTemplate(dockTemplate(ctx)));
}

function onWindowState(state: WindowState): void {
  windowState = state;
  if (state.theme !== saved.theme) save({ theme: state.theme });
  // Native parts (menus, dialogs, the title bar) follow the theme the window shows.
  if (nativeTheme.themeSource !== state.theme) nativeTheme.themeSource = state.theme;
  if (mainWindow) {
    mainWindow.setBackgroundColor(pageColour());
    mainWindow.setTitle(windowTitle(state.folder));
  }
  updateMenus();
  if (!listening) {
    listening = true;
    const now = waiting;
    waiting = [];
    for (const command of now) mainWindow?.webContents.send(CHANNELS.onCommand, command);
  }
}

/** Asks before a quit or a close stops a running eval, and stops it if the person agrees. */
async function stopRunFirst(action: 'quit' | 'close'): Promise<boolean> {
  if (stopChosen) return true;
  if (asking) {
    if (action === 'quit') quitWaiting = true;
    return false;
  }
  asking = true;
  try {
    const options: MessageBoxOptions = {
      type: 'warning',
      message: 'An eval is still running.',
      detail: action === 'quit' ? 'Quitting gg-eval stops it.' : 'Closing the window stops it.',
      buttons: [action === 'quit' ? 'Stop and Quit' : 'Stop and Close', 'Keep Running'],
      defaultId: 1,
      cancelId: 1,
      noLink: true,
    };
    const { response } = mainWindow
      ? await dialog.showMessageBox(mainWindow, options)
      : await dialog.showMessageBox(options);
    if (response !== 0) {
      quitWaiting = false;
      return false;
    }
    stopChosen = true;
    await stopRun();
    return true;
  } finally {
    asking = false;
  }
}

function createWindow(): void {
  const place = placeWindow(saved.bounds, screens());
  const window = new BrowserWindow({
    ...place,
    minWidth: SIZE.minWidth,
    minHeight: SIZE.minHeight,
    title: windowTitle(null),
    show: false,
    backgroundColor: pageColour(),
    // On macOS the sidebar runs to the top of the window, with the traffic lights over its header.
    ...(mac
      ? { titleBarStyle: 'hiddenInset' as const, trafficLightPosition: { x: 20, y: 20 } }
      : {}),
    ...(process.platform === 'linux' ? { icon: iconFile } : {}),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      nodeIntegrationInWorker: false,
      webviewTag: false,
      spellcheck: false,
    },
  });
  mainWindow = window;
  listening = false;
  stopChosen = false;
  window.once('ready-to-show', () => {
    if (saved.maximized) window.maximize();
    window.show();
  });
  // The title names the open repository, whatever the page's own title says.
  window.on('page-title-updated', (e) => {
    e.preventDefault();
  });
  window.webContents.on('did-start-loading', () => {
    listening = false;
  });
  window.on('enter-full-screen', () => {
    tell({ command: 'full-screen-on' });
  });
  window.on('leave-full-screen', () => {
    tell({ command: 'full-screen-off' });
  });
  window.on('close', (e) => {
    save({ bounds: window.getNormalBounds(), maximized: window.isMaximized() });
    if (quitting || stopChosen || !runGoing()) return;
    e.preventDefault();
    void stopRunFirst('close').then((stopped) => {
      if (!stopped) return;
      window.close();
      if (quitWaiting) {
        quitWaiting = false;
        app.quit();
      }
    });
  });
  window.on('closed', () => {
    mainWindow = null;
    listening = false;
    // Commands for this window go with it, not to the next one.
    waiting = [];
    windowState = { ...NO_WINDOW, theme: windowState.theme };
    updateMenus();
    // Nothing could show what they return, or stop them.
    stopAll();
  });

  if (!app.isPackaged) {
    window.webContents.on('console-message', (details) => {
      if (details.level === 'error' || details.level === 'warning') {
        console.log(
          `[renderer ${details.level}] ${details.message} (${details.sourceId}:${String(details.lineNumber)})`,
        );
      }
    });
  }

  // The page leaves room for the traffic lights when it is told the title bar is inset.
  const query = mac ? { titlebar: 'inset' } : undefined;
  if (devServer) {
    const url = new URL(devServer);
    if (query) url.searchParams.set('titlebar', query.titlebar);
    void window.loadURL(url.href);
  } else void window.loadFile(indexFile, query ? { query } : {});
}

app.setAboutPanelOptions({
  applicationName: 'gg-eval',
  applicationVersion: app.getVersion(),
  // No build number in brackets after the version.
  version: '',
  copyright: 'Copyright © 2026 Corridor. Apache-2.0.',
  credits: 'Runs public evals on your own agents.',
  website: LINKS.repo,
  authors: ['Corridor'],
  iconPath: iconFile,
});

void app.whenReady().then(() => {
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => {
    callback(false);
  });
  session.defaultSession.setPermissionCheckHandler(() => false);
  if (mac && !app.isPackaged && fs.existsSync(iconFile)) app.dock?.setIcon(iconFile);

  const store = new RepoStore(path.join(app.getPath('userData'), 'settings.json'));
  repos = store;
  // Read in the background, capped at 5 s. An engine call made before it finishes waits for it.
  // For the engine only, never the window. Joined once, when the read finishes.
  let engineEnv: NodeJS.ProcessEnv = process.env;
  const loginRead = readLoginEnv({
    shell: process.env.SHELL,
    platform: process.platform,
    fromTerminal: Boolean(process.stdout.isTTY || process.stdin.isTTY),
    log: (line) => console.log(line),
  }).then((found) => {
    engineEnv = addLoginEnv(process.env, found, process.platform);
  });
  const connections = new Connections(
    path.join(app.getPath('userData'), 'connections.json'),
    systemSafe(safeStorage, process.platform),
  );
  const engine = (command?: string, trying?: Record<string, Sent>) => {
    const found = resolveEngine({
      env: engineEnv,
      packaged: app.isPackaged,
      appPath: app.getAppPath(),
      resourcesPath: process.resourcesPath,
      dataPath: app.getPath('userData'),
      platform: process.platform,
      home: os.homedir(),
      isExecutable,
    });
    return withKeys(found, command, connections, trying);
  };
  registerIpc({
    engine,
    ready: loginRead,
    repos: store,
    connections,
    trusted,
    onWindowState,
    onReposChanged: updateMenus,
    sendFeedback,
  });
  updateMenus();
  createWindow();

  // Folders deleted while the app was in the back come off Open Recent and the Dock menu.
  app.on('browser-window-focus', updateMenus);
  app.on('did-become-active', updateMenus);

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('second-instance', () => {
  if (!app.isReady()) return;
  if (mainWindow === null) {
    createWindow();
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.focus();
});

app.on('window-all-closed', () => {
  if (!mac) app.quit();
});

// A quit while an eval runs asks first, then stops the run and waits for it before going on.
app.on('before-quit', (e) => {
  if (quitting) return;
  if (runGoing() && !stopChosen) {
    e.preventDefault();
    void stopRunFirst('quit').then((stopped) => {
      if (stopped) {
        quitting = true;
        app.quit();
      }
    });
    return;
  }
  quitting = true;
});

app.on('will-quit', killAll);
