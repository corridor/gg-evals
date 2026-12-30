import { createHash } from 'node:crypto';

/** The id that fake-engine.mjs gives an agent. */
export const idOf = (name: string, file: string): string =>
  createHash('sha256').update(`${name} ${file}`).digest('hex');
