import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { defineConfig, type Plugin } from 'vite';

// The preview of a shared result takes the window's policy, so its one inline stylesheet is allowed by its hash.
// The dev server needs every inline style, and a hash would turn 'unsafe-inline' off.
// HTML reads a stylesheet with its line ends as LF, and hashes that, so a CRLF checkout hashes the same.
export function styleHash(css: string): string {
  const read = css.replace(/\r\n?/g, '\n').trim();
  return `'sha256-${createHash('sha256').update(read).digest('base64')}'`;
}
const shareStyle = styleHash(
  readFileSync(new URL('./src/main/share.css', import.meta.url), 'utf8'),
);

// No remote sources and no inline script. The dev server also needs inline styles and its websocket.
export function contentSecurityPolicy(dev: boolean): string {
  return [
    "default-src 'none'",
    "script-src 'self'",
    dev ? "style-src 'self' 'unsafe-inline'" : `style-src 'self' ${shareStyle}`,
    "img-src 'self' data:",
    "font-src 'self'",
    dev ? "connect-src 'self' ws://localhost:*" : "connect-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
  ].join('; ');
}

const csp: Plugin = {
  name: 'gg-eval-csp',
  transformIndexHtml: (_html, ctx) => [
    {
      tag: 'meta',
      attrs: {
        'http-equiv': 'Content-Security-Policy',
        content: contentSecurityPolicy(ctx.server !== undefined),
      },
      injectTo: 'head-prepend',
    },
  ],
};

export default defineConfig({
  plugins: [csp],
  // Nothing is inlined: the policy above refuses a font that is a data: URL, as Vite makes of a small one.
  // licenses.md lists the licenses of the libraries bundled into the page, to ship with the app.
  build: {
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    license: { fileName: 'licenses.md' },
  },
});
