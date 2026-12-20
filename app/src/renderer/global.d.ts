import type { GgEvalApi } from '../shared/api';

declare global {
  interface Window {
    ggEval: GgEvalApi;
  }
}
