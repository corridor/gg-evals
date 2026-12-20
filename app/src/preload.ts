import { contextBridge, ipcRenderer } from 'electron';
import type { GgEvalApi } from './shared/api';
import { CHANNELS } from './shared/channels';

const api: GgEvalApi = {
  status: () => ipcRenderer.invoke(CHANNELS.status),
  catalog: () => ipcRenderer.invoke(CHANNELS.catalog),
  recentRepos: () => ipcRenderer.invoke(CHANNELS.recentRepos),
  chooseRepo: () => ipcRenderer.invoke(CHANNELS.chooseRepo),
  find: (repo) => ipcRenderer.invoke(CHANNELS.find, repo),
  add: (repo, names) => ipcRenderer.invoke(CHANNELS.add, repo, names),
  suggest: (repo, agent, again) => ipcRenderer.invoke(CHANNELS.suggest, repo, agent, again),
  run: (repo, evalId, agent, tasks) => ipcRenderer.invoke(CHANNELS.run, repo, evalId, agent, tasks),
  results: (repo) => ipcRenderer.invoke(CHANNELS.results, repo),
  leaveRepo: (repo) => ipcRenderer.invoke(CHANNELS.leaveRepo, repo),
  cancelRun: () => ipcRenderer.invoke(CHANNELS.cancelRun),
  copyText: (text) => ipcRenderer.invoke(CHANNELS.copyText, text),
  openLink: (url) => ipcRenderer.invoke(CHANNELS.openLink, url),
  showLog: (path) => ipcRenderer.invoke(CHANNELS.showLog, path),
};

contextBridge.exposeInMainWorld('ggEval', api);
