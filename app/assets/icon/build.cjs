// Remakes icon.icns, icon.ico and icon.png from icon.svg and icon-small.svg: `npm run icons`, on macOS
// (iconutil makes the .icns). Chromium draws the SVGs, in a window that is never shown.
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { app, BrowserWindow } = require('electron');

const here = __dirname;
// 32 px and under use the bolder drawing.
const source = (size) => path.join(here, size <= 32 ? 'icon-small.svg' : 'icon.svg');

async function render(win, size) {
  const svg = fs.readFileSync(source(size)).toString('base64');
  const url = await win.webContents.executeJavaScript(`new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = ${size};
      canvas.height = ${size};
      const g = canvas.getContext('2d');
      g.imageSmoothingQuality = 'high';
      g.drawImage(img, 0, 0, ${size}, ${size});
      resolve(canvas.toDataURL('image/png'));
    };
    img.onerror = () => reject(new Error('The SVG did not load.'));
    img.src = 'data:image/svg+xml;base64,${svg}';
  })`);
  return Buffer.from(url.slice(url.indexOf(',') + 1), 'base64');
}

// An .ico holding PNGs, which Windows reads from Vista on.
function ico(images) {
  const header = Buffer.alloc(6 + 16 * images.length);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(images.length, 4);
  let offset = header.length;
  images.forEach(({ size, png }, i) => {
    const at = 6 + 16 * i;
    header.writeUInt8(size >= 256 ? 0 : size, at);
    header.writeUInt8(size >= 256 ? 0 : size, at + 1);
    header.writeUInt16LE(1, at + 4);
    header.writeUInt16LE(32, at + 6);
    header.writeUInt32LE(png.length, at + 8);
    header.writeUInt32LE(offset, at + 12);
    offset += png.length;
  });
  return Buffer.concat([header, ...images.map((i) => i.png)]);
}

app.dock?.hide();
app.whenReady().then(async () => {
  const win = new BrowserWindow({ show: false, webPreferences: { offscreen: true } });
  await win.loadURL('about:blank');
  const sizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024];
  const png = {};
  for (const size of sizes) png[size] = await render(win, size);

  fs.writeFileSync(path.join(here, 'icon.png'), png[512]);
  fs.writeFileSync(
    path.join(here, 'icon.ico'),
    ico([16, 24, 32, 48, 64, 128, 256].map((size) => ({ size, png: png[size] }))),
  );

  const set = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-icon-'));
  const iconset = path.join(set, 'icon.iconset');
  fs.mkdirSync(iconset);
  for (const size of [16, 32, 128, 256, 512]) {
    fs.writeFileSync(path.join(iconset, `icon_${size}x${size}.png`), png[size]);
    fs.writeFileSync(path.join(iconset, `icon_${size}x${size}@2x.png`), png[size * 2]);
  }
  execFileSync('iconutil', ['-c', 'icns', iconset, '-o', path.join(here, 'icon.icns')]);
  fs.rmSync(set, { recursive: true, force: true });
  console.log('Wrote icon.icns, icon.ico and icon.png.');
  app.exit(0);
});
