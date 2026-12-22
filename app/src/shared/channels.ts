import type { GgEvalApi } from './api';

export const CHANNELS = {
  status: 'gg-eval:status',
  catalog: 'gg-eval:catalog',
  recentRepos: 'gg-eval:recent-repos',
  chooseRepo: 'gg-eval:choose-repo',
  find: 'gg-eval:find',
  add: 'gg-eval:add',
  propose: 'gg-eval:propose',
  cancelPropose: 'gg-eval:cancel-propose',
  accept: 'gg-eval:accept',
  suggest: 'gg-eval:suggest',
  run: 'gg-eval:run',
  checkContainers: 'gg-eval:check-containers',
  results: 'gg-eval:results',
  showRun: 'gg-eval:show-run',
  sharePreview: 'gg-eval:share-preview',
  shareSave: 'gg-eval:share-save',
  leaveRepo: 'gg-eval:leave-repo',
  cancelRun: 'gg-eval:cancel-run',
  copyText: 'gg-eval:copy-text',
  openLink: 'gg-eval:open-link',
  showLog: 'gg-eval:show-log',
  windowState: 'gg-eval:window-state',
  // The channels the other way: the main process sends on them, the window only listens.
  onRunProgress: 'gg-eval:run-progress',
  onCommand: 'gg-eval:command',
} as const satisfies Record<keyof GgEvalApi, string>;
