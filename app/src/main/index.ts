import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { app, BrowserWindow, type IpcMainInvokeEvent, nativeTheme, session } from 'electron';
import squirrelEvent from 'electron-squirrel-startup';
import { resolveEngine } from './engine-command';
import { killAll, registerIpc, stopAll } from './ipc';
import { RepoStore } from './repos';

app.enableSandbox();

// The Windows installer runs the app to add or remove its shortcuts; that run quits at once.
if (squirrelEvent) app.exit(0);
else if (!app.requestSingleInstanceLock()) app.exit(0);

const devServer = MAIN_WINDOW_VITE_DEV_SERVER_URL as string | undefined;
const indexFile = path.join(__dirname, `../renderer/${MAIN_WINDOW_VITE_NAME}/index.html`);
let mainWindow: BrowserWindow | null = null;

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
  contents.on('will-attach-webview', (e) => {
    e.preventDefault();
  });
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
});

function createWindow(): void {
  const window = new BrowserWindow({
    width: 1100,
    height: 760,
    minWidth: 820,
    minHeight: 560,
    title: 'gg-eval',
    show: false,
    // --surface-lowest of the design tokens, so the window doesn't flash another colour before the page draws.
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#181c22' : '#ffffff',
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
  window.once('ready-to-show', () => {
    window.show();
  });
  window.on('closed', () => {
    mainWindow = null;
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

  if (devServer) void window.loadURL(devServer);
  else void window.loadFile(indexFile);
}

void app.whenReady().then(() => {
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => {
    callback(false);
  });
  session.defaultSession.setPermissionCheckHandler(() => false);

  const repos = new RepoStore(path.join(app.getPath('userData'), 'settings.json'));
  const engine = () =>
    resolveEngine({
      env: process.env,
      packaged: app.isPackaged,
      appPath: app.getAppPath(),
      resourcesPath: process.resourcesPath,
      dataPath: app.getPath('userData'),
      platform: process.platform,
      home: os.homedir(),
      isExecutable,
    });
  registerIpc({ engine, repos, trusted });
  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('second-instance', () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', killAll);
