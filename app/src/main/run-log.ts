import fs from 'node:fs';
import path from 'node:path';

// biome-ignore lint/suspicious/noControlCharactersInRegex: it finds control characters.
const CONTROL = /[\u0000-\u001f\u007f]/;

/**
 * Whether `file` is a run's log in the repository's own folder of logs. A repository can come from anyone, so a link
 * on the way, to have the app read or reveal something elsewhere, doesn't count.
 */
export function isRunLog(repo: string, file: unknown): file is string {
  if (typeof file !== 'string' || !path.isAbsolute(file) || CONTROL.test(file)) return false;
  // No `..`: the system takes one after a link as the link's target's parent, and the path's text says otherwise.
  if (file.split(/[\\/]/).includes('..')) return false;
  if (!['.eval', '.json'].includes(path.extname(file))) return false;
  const top = path.join(repo, '.gg-eval');
  const folder = path.join(top, 'logs');
  try {
    if (fs.lstatSync(top).isSymbolicLink() || fs.lstatSync(folder).isSymbolicLink()) return false;
    if (!fs.lstatSync(file).isFile()) return false;
    return fs.realpathSync(path.dirname(file)) === fs.realpathSync(folder);
  } catch {
    return false;
  }
}
