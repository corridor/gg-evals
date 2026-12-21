import { contextBridge, type IpcRendererEvent, ipcRenderer } from 'electron';
import type { GgEvalApi, RunProgress } from './shared/api';
import { CHANNELS } from './shared/channels';
import { parseGgLogin } from './shared/gg-login';
import { parseCommand } from './shared/window';

const api: GgEvalApi = {
  status: () => ipcRenderer.invoke(CHANNELS.status),
  catalog: () => ipcRenderer.invoke(CHANNELS.catalog),
  recentRepos: () => ipcRenderer.invoke(CHANNELS.recentRepos),
  chooseRepo: () => ipcRenderer.invoke(CHANNELS.chooseRepo),
  find: (repo) => ipcRenderer.invoke(CHANNELS.find, repo),
  add: (repo, names) => ipcRenderer.invoke(CHANNELS.add, repo, names),
  suggest: (repo, agent, again) => ipcRenderer.invoke(CHANNELS.suggest, repo, agent, again),
  run: (repo, evalId, agent, tasks, userModel, grader) =>
    ipcRenderer.invoke(CHANNELS.run, repo, evalId, agent, tasks, userModel, grader),
  // The page gets the checked progress alone, never the event, which would reach into Electron.
  onRunProgress: (listener) => {
    const heard = (_event: IpcRendererEvent, progress: RunProgress) => {
      listener(progress);
    };
    ipcRenderer.on(CHANNELS.onRunProgress, heard);
    return () => {
      ipcRenderer.removeListener(CHANNELS.onRunProgress, heard);
    };
  },
  results: (repo) => ipcRenderer.invoke(CHANNELS.results, repo),
  leaveRepo: (repo) => ipcRenderer.invoke(CHANNELS.leaveRepo, repo),
  cancelRun: () => ipcRenderer.invoke(CHANNELS.cancelRun),
  copyText: (text) => ipcRenderer.invoke(CHANNELS.copyText, text),
  openLink: (url) => ipcRenderer.invoke(CHANNELS.openLink, url),
  showLog: (path) => ipcRenderer.invoke(CHANNELS.showLog, path),
  // Only a command on the fixed list reaches the page.
  onCommand: (listener) => {
    const heard = (_event: IpcRendererEvent, message: unknown) => {
      const command = parseCommand(message);
      if (command) listener(command);
    };
    ipcRenderer.on(CHANNELS.onCommand, heard);
    return () => {
      ipcRenderer.removeListener(CHANNELS.onCommand, heard);
    };
  },
  windowState: (state) => ipcRenderer.invoke(CHANNELS.windowState, state),
  // Nothing goes from the window to gg-login: these take no arguments.
  ggLogin: () => ipcRenderer.invoke(CHANNELS.ggLogin),
  retryGgLogin: () => ipcRenderer.invoke(CHANNELS.retryGgLogin),
  onGgLogin: (listener) => {
    const heard = (_event: IpcRendererEvent, message: unknown) => {
      const service = parseGgLogin(message);
      if (service) listener(service);
    };
    ipcRenderer.on(CHANNELS.onGgLogin, heard);
    return () => {
      ipcRenderer.removeListener(CHANNELS.onGgLogin, heard);
    };
  },
};

contextBridge.exposeInMainWorld('ggEval', api);
