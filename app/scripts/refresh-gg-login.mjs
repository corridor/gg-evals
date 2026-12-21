// Replaces the bundled gg-login with the one at a tag, from a clone of https://github.com/corridor/gg-login, and
// records where it came from. Fetch the tag into the clone first: this reads the clone and nothing else.
//
//   node scripts/refresh-gg-login.mjs v0.2.0 ../../gg-login

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const [tag, clone] = process.argv.slice(2);
if (!tag || !clone) {
  console.error('Usage: node scripts/refresh-gg-login.mjs <tag> <path to a gg-login clone>');
  process.exit(1);
}
const git = (...args) =>
  execFileSync('git', ['-C', clone, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
let commit;
try {
  commit = git('rev-parse', '--verify', `${tag}^{commit}`).toString().trim();
} catch {
  console.error(`${clone} has no ${tag}. Fetch the tags into it first.`);
  process.exit(1);
}
const script = git('show', `${commit}:bin/gg-login.mjs`);
const license = git('show', `${commit}:LICENSE`);
const version = /const VERSION = '([^']+)'/.exec(script.toString())?.[1];
if (`v${version}` !== tag) {
  console.error(`${tag} holds gg-login ${version ?? '(no version found)'}, not ${tag.slice(1)}.`);
  process.exit(1);
}
const sha256 = createHash('sha256').update(script).digest('hex');

const dir = path.join(import.meta.dirname, '..', 'vendor', 'gg-login');
fs.writeFileSync(path.join(dir, 'gg-login.mjs'), script, { mode: 0o755 });
fs.writeFileSync(path.join(dir, 'LICENSE'), license);
fs.writeFileSync(
  path.join(dir, 'README.md'),
  `# gg-login

\`gg-login.mjs\` is \`bin/gg-login.mjs\` from https://github.com/corridor/gg-login, unchanged: tag ${tag}, commit ${commit}, SHA-256 \`${sha256}\`. Its license is in \`LICENSE\`.

Don't edit it here. To update it, fetch the new tag into a clone of gg-login and run \`node scripts/refresh-gg-login.mjs <tag> <clone>\`.
`,
);
console.log(`gg-login ${tag} (${commit.slice(0, 7)}), SHA-256 ${sha256}`);
