import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { FuseV1Options, FuseVersion } from '@electron/fuses';
import { MakerDeb } from '@electron-forge/maker-deb';
import { MakerDMG } from '@electron-forge/maker-dmg';
import { MakerSquirrel } from '@electron-forge/maker-squirrel';
import { MakerZIP } from '@electron-forge/maker-zip';
import { FusesPlugin } from '@electron-forge/plugin-fuses';
import { VitePlugin } from '@electron-forge/plugin-vite';
import type { ForgeConfig } from '@electron-forge/shared-types';

const engineSource = path.resolve(import.meta.dirname, '..', 'engine');
const engineStaged = path.resolve(import.meta.dirname, '.engine-resource', 'engine');
// Made from icon.svg by `npm run icons`. The packager adds .icns on macOS and .ico on Windows.
const icon = path.resolve(import.meta.dirname, 'assets', 'icon', 'icon');

// Only what `uv run` needs, so a local .venv or caches in engine/ never end up in the app.
function stageEngine(): void {
  fs.rmSync(engineStaged, { recursive: true, force: true });
  fs.mkdirSync(engineStaged, { recursive: true });
  for (const file of ['pyproject.toml', 'uv.lock', 'README.md']) {
    fs.copyFileSync(path.join(engineSource, file), path.join(engineStaged, file));
  }
  fs.cpSync(path.join(engineSource, 'src'), path.join(engineStaged, 'src'), {
    recursive: true,
    filter: (src) => path.basename(src) !== '__pycache__' && !src.endsWith('.pyc'),
  });
}

// macOS signing switches on only when the release workflow has imported a certificate and says so
// with SIGN_MAC; without it the build is unsigned.
const appleId = process.env.APPLE_ID || undefined;
const appleAppPassword = process.env.APPLE_APP_SPECIFIC_PASSWORD || undefined;
const appleTeamId = process.env.APPLE_TEAM_ID || undefined;
const signMac =
  process.platform === 'darwin' &&
  process.env.SIGN_MAC === 'true' &&
  appleId &&
  appleAppPassword &&
  appleTeamId;

const config: ForgeConfig = {
  packagerConfig: {
    name: 'gg-eval',
    icon,
    appCopyright: 'Copyright © 2026 Corridor',
    // gg tools live under genguardx.ai (ggskills.genguardx.ai), so the app's id follows it. Changing it
    // after a release would make macOS treat the app as a different one.
    appBundleId: 'ai.genguardx.gg-eval',
    appCategoryType: 'public.app-category.developer-tools',
    asar: true,
    // icon.png is the window's icon on Linux, and the About panel's on Linux and Windows.
    extraResource: [engineStaged, `${icon}.png`],
    ...(signMac
      ? {
          // The Developer ID certificate is in the keychain; osx-sign finds it there.
          osxSign: {},
          osxNotarize: { appleId, appleIdPassword: appleAppPassword, teamId: appleTeamId },
        }
      : {}),
  },
  hooks: {
    prePackage: () => {
      stageEngine();
      return Promise.resolve();
    },
    // Packaging rewrites Info.plist and flips fuses after Electron's own ad-hoc signature, which breaks it, and macOS
    // on Apple silicon calls an app with a broken signature damaged. Without a Developer ID, sign it again, ad hoc.
    postPackage: (_config, { platform, outputPaths }) => {
      if (platform === 'darwin' && process.platform === 'darwin' && !signMac)
        for (const folder of outputPaths)
          execFileSync(
            'codesign',
            ['--force', '--deep', '--sign', '-', path.join(folder, 'gg-eval.app')],
            {
              stdio: 'inherit',
            },
          );
      return Promise.resolve();
    },
  },
  // Each maker runs only on the platform it supports, so one config serves all three systems.
  makers: [
    new MakerZIP({}),
    new MakerDMG({ format: 'ULFO', icon: `${icon}.icns` }),
    new MakerSquirrel({
      title: 'gg-eval',
      authors: 'Corridor',
      setupExe: 'gg-eval-Setup.exe',
      setupIcon: `${icon}.ico`,
      // Apps & features shows the icon from this address. It is the same file, from the repository.
      iconUrl:
        'https://raw.githubusercontent.com/corridor/gg-evals/master/app/assets/icon/icon.ico',
    }),
    new MakerDeb({
      options: {
        bin: 'gg-eval',
        productName: 'gg-eval',
        genericName: 'Eval runner',
        maintainer: 'Corridor',
        homepage: 'https://github.com/corridor/gg-evals',
        icon: `${icon}.png`,
        categories: ['Development'],
      },
    }),
  ],
  plugins: [
    new VitePlugin({
      build: [
        { entry: 'src/main/index.ts', config: 'vite.main.config.mts', target: 'main' },
        { entry: 'src/preload.ts', config: 'vite.preload.config.mts', target: 'preload' },
      ],
      renderer: [{ name: 'main_window', config: 'vite.renderer.config.mts' }],
    }),
    new FusesPlugin({
      version: FuseVersion.V1,
      [FuseV1Options.RunAsNode]: false,
      [FuseV1Options.EnableCookieEncryption]: true,
      [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
      [FuseV1Options.EnableNodeCliInspectArguments]: false,
      [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
      [FuseV1Options.OnlyLoadAppFromAsar]: true,
    }),
  ],
};

export default config;
