// gg-login as the main process runs it, told to the window. The window checks each message with parseGgLogin.

export const GG_LOGIN_STATES = ['starting', 'ours', 'theirs', 'failed'] as const;
export type GgLoginStateName = (typeof GG_LOGIN_STATES)[number];

/**
 * `ours`: gg-eval started it and it answers. `theirs`: one was already running, so gg-eval uses that one.
 * `failed`: gg-eval couldn't start it, for `reason`.
 */
export interface GgLoginService {
  state: GgLoginStateName;
  reason: string | null;
  /** What gg-login last wrote, oldest first. Sent only once it has failed. */
  output: string[];
}

export const MAX_OUTPUT_LINES = 40;
export const MAX_OUTPUT_LINE = 500;
const MAX_REASON = 500;

export const GG_LOGIN_STARTING: GgLoginService = { state: 'starting', reason: null, output: [] };

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

export function parseGgLogin(value: unknown): GgLoginService | null {
  if (!isRecord(value)) return null;
  const keys = ['state', 'reason', 'output'];
  if (Object.keys(value).length !== keys.length || !keys.every((k) => k in value)) return null;
  const { state, reason, output } = value;
  if (!(GG_LOGIN_STATES as readonly unknown[]).includes(state)) return null;
  if (reason !== null && (typeof reason !== 'string' || reason.length > MAX_REASON)) return null;
  if (!Array.isArray(output) || output.length > MAX_OUTPUT_LINES) return null;
  if (!output.every((l) => typeof l === 'string' && l.length <= MAX_OUTPUT_LINE)) return null;
  return { state: state as GgLoginStateName, reason, output: output as string[] };
}
