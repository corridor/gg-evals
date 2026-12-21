import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import config from '../forge.config.mjs';

const dir = path.join(import.meta.dirname, '..', 'vendor', 'gg-login');

describe('the bundled gg-login', () => {
  it('is the file its README records, unchanged', () => {
    const readme = fs.readFileSync(path.join(dir, 'README.md'), 'utf8');
    const recorded = /SHA-256 `([0-9a-f]{64})`/.exec(readme)?.[1];
    const script = fs.readFileSync(path.join(dir, 'gg-login.mjs'));
    expect(createHash('sha256').update(script).digest('hex')).toBe(recorded);
    const tag = /tag (v[\d.]+)/.exec(readme)?.[1];
    expect(script.toString()).toContain(`const VERSION = '${tag?.slice(1)}'`);
  });

  it('ships in the app with its license', () => {
    expect(fs.existsSync(path.join(dir, 'LICENSE'))).toBe(true);
    expect(config.packagerConfig?.extraResource).toContain(dir);
  });
});
