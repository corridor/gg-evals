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
} as const satisfies Record<keyof GgEvalApi, string>;
