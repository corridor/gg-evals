#!/usr/bin/env node
// A stand-in for gg-login that answers /health on --port, for the tests and the app's hidden-window checks.
//
// FAKE_GG_LOGIN_MODE: ok (default), crash (says why on stderr and exits 1), silent (runs, never listens)
// FAKE_GG_LOGIN_ENV: a file to write the environment it was started with to, as JSON
// FAKE_GG_LOGIN_CLIS: the CLIs it says it found, comma-separated (default claude,codex)

import fs from 'node:fs';
import http from 'node:http';

const env = process.env;
const at = process.argv.indexOf('--port');
const port = Number(at === -1 ? (env.GG_LOGIN_PORT ?? 5180) : process.argv[at + 1]);
const mode = env.FAKE_GG_LOGIN_MODE ?? 'ok';
if (env.FAKE_GG_LOGIN_ENV) fs.writeFileSync(env.FAKE_GG_LOGIN_ENV, JSON.stringify(env));

// Like gg-login, an ES module that waits at the top level before it listens.
await new Promise((resolve) => setTimeout(resolve, 50));

if (mode === 'crash') {
  console.error('fake gg-login: something went wrong');
  process.exit(1);
}
if (mode === 'silent') setInterval(() => {}, 1000);
else {
  const clis = (env.FAKE_GG_LOGIN_CLIS ?? 'claude,codex').split(',').filter(Boolean);
  http
    .createServer((_req, res) => {
      const found = (c) => (clis.includes(c) ? { found: true, version: 'fake' } : { found: false });
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end(
        JSON.stringify({
          ok: true,
          name: 'gg-login',
          version: 'fake',
          allowed: true,
          clis: { claude: found('claude'), codex: found('codex') },
        }),
      );
    })
    .listen(port, '127.0.0.1', () => {
      console.log(`fake gg-login on ${port}`);
    });
}
