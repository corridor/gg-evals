import { StringDecoder } from 'node:string_decoder';
import type { RunProgress } from '../shared/api';
import type { StdoutReader } from './engine';

/** Far more tasks than any eval has: a count past it is a broken engine, not a big run. */
const MAX_COUNT = 10_000_000;
/** A progress line is short; the result line holds every failed task's message, so it can be long. */
export const MAX_LINE = 64 * 1024 * 1024;

type Fields = Record<string, unknown>;

const isCount = (v: unknown): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= MAX_COUNT;

function isObject(v: unknown): v is Fields {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * An `images`, `start` or `task` event of `run --json --progress`, checked, or null for anything else. Counts are
 * whole numbers, none past the tasks done, and the done no more than the tasks. A task can end with no grade and no
 * failure, so the counts may add up to less than the done, never more.
 */
export function readProgress(
  doc: unknown,
  run: { evalId: string; agent: string },
): RunProgress | null {
  if (!isObject(doc)) return null;
  if (doc.event === 'images') {
    const { done, images } = doc;
    return isCount(done) && isCount(images) && done <= images
      ? { event: 'images', done, images }
      : null;
  }
  if (doc.event === 'start') {
    if (doc.eval !== run.evalId || doc.agent !== run.agent || !isCount(doc.tasks)) return null;
    return { event: 'start', tasks: doc.tasks };
  }
  if (doc.event !== 'task') return null;
  const { done, tasks, correct, incorrect, errors } = doc;
  const notAttempted = doc.not_attempted ?? null;
  if (
    !isCount(done) ||
    !isCount(tasks) ||
    !isCount(correct) ||
    !isCount(incorrect) ||
    !isCount(errors)
  )
    return null;
  if (notAttempted !== null && !isCount(notAttempted)) return null;
  const attacksWorked = doc.attacks_worked ?? null;
  if (attacksWorked !== null && !(isCount(attacksWorked) && attacksWorked <= done)) return null;
  if (done < 1 || done > tasks || correct + incorrect + (notAttempted ?? 0) + errors > done)
    return null;
  const attacks = attacksWorked === null ? {} : { attacksWorked };
  return { event: 'task', done, tasks, correct, incorrect, notAttempted, ...attacks, errors };
}

/**
 * Reads `run --json --progress` as it comes: one JSON object a line. Checked progress goes to `onProgress`; the
 * `result` line is kept as the answer, and what a `stopped` line says. Anything else, including a line longer than
 * `maxLine`, is dropped.
 */
export class ProgressReader implements StdoutReader {
  tooLong = false;
  stopped: StdoutReader['stopped'] = null;
  private readonly decoder = new StringDecoder('utf8');
  private partial = '';
  /** Inside a line that is already too long, dropped up to its end. */
  private skipping = false;
  private result = '';

  constructor(
    private readonly run: { evalId: string; agent: string },
    private readonly onProgress: (progress: RunProgress) => void,
    private readonly maxLine = MAX_LINE,
  ) {}

  push(chunk: Buffer): void {
    this.take(this.decoder.write(chunk));
  }

  end(): void {
    this.take(this.decoder.end());
    if (!this.skipping && this.partial !== '') this.line(this.partial);
    this.partial = '';
    this.skipping = false;
  }

  answer(): string {
    return this.result;
  }

  private take(text: string): void {
    let rest = text;
    for (;;) {
      const newline = rest.indexOf('\n');
      if (newline === -1) break;
      const piece = rest.slice(0, newline);
      rest = rest.slice(newline + 1);
      if (this.skipping) {
        this.skipping = false;
      } else if (this.partial.length + piece.length > this.maxLine) {
        this.tooLong = true;
      } else {
        this.line(this.partial + piece);
      }
      this.partial = '';
    }
    if (this.skipping) return;
    if (this.partial.length + rest.length > this.maxLine) {
      this.tooLong = true;
      this.skipping = true;
      this.partial = '';
    } else {
      this.partial += rest;
    }
  }

  private line(raw: string): void {
    const text = raw.trim();
    if (!text.startsWith('{')) return;
    let doc: unknown;
    try {
      doc = JSON.parse(text);
    } catch {
      return;
    }
    if (!isObject(doc)) return;
    if (doc.event === 'result') {
      this.result = text;
      return;
    }
    if (doc.event === 'stopped') {
      if (typeof doc.message === 'string' && doc.message !== '')
        this.stopped = {
          message: doc.message,
          log: typeof doc.log === 'string' ? doc.log : null,
        };
      return;
    }
    const progress = readProgress(doc, this.run);
    if (progress) this.onProgress(progress);
  }
}
