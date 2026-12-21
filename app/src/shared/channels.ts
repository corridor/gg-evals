import type { GgEvalApi } from './api';

export const CHANNELS = {
  status: 'gg-eval:status',
  catalog: 'gg-eval:catalog',
  recentRepos: 'gg-eval:recent-repos',
  chooseRepo: 'gg-eval:choose-repo',
  find: 'gg-eval:find',
  add: 'gg-eval:add',
  suggest: 'gg-eval:suggest',
  run: 'gg-eval:run',
  results: 'gg-eval:results',
  leaveRepo: 'gg-eval:leave-repo',
  cancelRun: 'gg-eval:cancel-run',
  copyText: 'gg-eval:copy-text',
  openLink: 'gg-eval:open-link',
  showLog: 'gg-eval:show-log',
  windowState: 'gg-eval:window-state',
  ggLogin: 'gg-eval:gg-login',
  retryGgLogin: 'gg-eval:retry-gg-login',
  // The channels the other way: the main process sends on them, the window only listens.
  onRunProgress: 'gg-eval:run-progress',
  onCommand: 'gg-eval:command',
  onGgLogin: 'gg-eval:gg-login-changed',
} as const satisfies Record<keyof GgEvalApi, string>;
