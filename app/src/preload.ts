import { contextBridge, type IpcRendererEvent, ipcRenderer } from 'electron';
import type { GgEvalApi, LookProgress, RunProgress } from './shared/api';
import { CHANNELS } from './shared/channels';
import { parseCommand } from './shared/window';

const api: GgEvalApi = {
  status: (repo) => ipcRenderer.invoke(CHANNELS.status, repo),
  models: (repo) => ipcRenderer.invoke(CHANNELS.models, repo),
  catalog: () => ipcRenderer.invoke(CHANNELS.catalog),
  recentRepos: () => ipcRenderer.invoke(CHANNELS.recentRepos),
  chooseRepo: () => ipcRenderer.invoke(CHANNELS.chooseRepo),
  forgetRepo: (repo) => ipcRenderer.invoke(CHANNELS.forgetRepo, repo),
  find: (repo) => ipcRenderer.invoke(CHANNELS.find, repo),
  add: (repo, names) => ipcRenderer.invoke(CHANNELS.add, repo, names),
  addOther: (repo, agent) => ipcRenderer.invoke(CHANNELS.addOther, repo, agent),
  remove: (repo, names) => ipcRenderer.invoke(CHANNELS.remove, repo, names),
  openAgentsFile: (repo) => ipcRenderer.invoke(CHANNELS.openAgentsFile, repo),
  propose: (repo) => ipcRenderer.invoke(CHANNELS.propose, repo),
  cancelPropose: () => ipcRenderer.invoke(CHANNELS.cancelPropose),
  accept: (repo, id) => ipcRenderer.invoke(CHANNELS.accept, repo, id),
  tryAgent: (repo, agent, question) => ipcRenderer.invoke(CHANNELS.tryAgent, repo, agent, question),
  cancelTry: () => ipcRenderer.invoke(CHANNELS.cancelTry),
  onLookProgress: (listener) => {
    const heard = (_event: IpcRendererEvent, progress: LookProgress) => {
      listener(progress);
    };
    ipcRenderer.on(CHANNELS.onLookProgress, heard);
    return () => {
      ipcRenderer.removeListener(CHANNELS.onLookProgress, heard);
    };
  },
  suggest: (repo, agent, again, model) =>
    ipcRenderer.invoke(CHANNELS.suggest, repo, agent, again, model),
  folderToAgree: (repo, agent) => ipcRenderer.invoke(CHANNELS.folderToAgree, repo, agent),
  run: (repo, evalId, agent, tasks, userModel, grader, how, clicked) =>
    ipcRenderer.invoke(CHANNELS.run, repo, evalId, agent, tasks, userModel, grader, how, clicked),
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
  showRun: (repo, log, task) => ipcRenderer.invoke(CHANNELS.showRun, repo, log, task),
  sharePreview: (repo, log, options) =>
    ipcRenderer.invoke(CHANNELS.sharePreview, repo, log, options),
  shareSave: (token) => ipcRenderer.invoke(CHANNELS.shareSave, token),
  leaveRepo: (repo) => ipcRenderer.invoke(CHANNELS.leaveRepo, repo),
  cancelRun: () => ipcRenderer.invoke(CHANNELS.cancelRun),
  copyText: (text) => ipcRenderer.invoke(CHANNELS.copyText, text),
  openLink: (url) => ipcRenderer.invoke(CHANNELS.openLink, url),
  sendFeedback: () => ipcRenderer.invoke(CHANNELS.sendFeedback),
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
  saveKey: (provider, key, model) => ipcRenderer.invoke(CHANNELS.saveKey, provider, key, model),
  saveServer: (server) => ipcRenderer.invoke(CHANNELS.saveServer, server),
  removeConnection: (target) => ipcRenderer.invoke(CHANNELS.removeConnection, target),
  checkConnection: (target) => ipcRenderer.invoke(CHANNELS.checkConnection, target),
};

contextBridge.exposeInMainWorld('ggEval', api);
