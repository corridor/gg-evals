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

const env = (name: string): string | undefined => process.env[name]?.trim() || undefined;

// Signing switches on only when its secrets are in the environment (the release workflow sets
// them from repository secrets, if there are any). Without them the build is unsigned.
const appleId = env('APPLE_ID');
const appleAppPassword = env('APPLE_APP_SPECIFIC_PASSWORD');
const appleTeamId = env('APPLE_TEAM_ID');
const signMac = process.platform === 'darwin' && appleId && appleAppPassword && appleTeamId;

// A path to a .pfx file, which the workflow writes from a base64 secret.
const windowsCertificateFile = env('WINDOWS_CERTIFICATE_FILE');
const windowsCertificatePassword = env('WINDOWS_CERTIFICATE_PASSWORD');
const windowsSign =
  windowsCertificateFile && windowsCertificatePassword
    ? { certificateFile: windowsCertificateFile, certificatePassword: windowsCertificatePassword }
    : undefined;

const config: ForgeConfig = {
  packagerConfig: {
    name: 'gg-eval',
    asar: true,
    extraResource: [engineStaged],
    ...(signMac
      ? {
          // The Developer ID certificate is in the keychain; osx-sign finds it there.
          osxSign: {},
          osxNotarize: { appleId, appleIdPassword: appleAppPassword, teamId: appleTeamId },
        }
      : {}),
    ...(windowsSign ? { windowsSign } : {}),
  },
  hooks: {
    prePackage: () => {
      stageEngine();
      return Promise.resolve();
    },
  },
  // Each maker runs only on the platform it supports, so one config serves all three systems.
  makers: [
    new MakerZIP({}),
    new MakerDMG({ format: 'ULFO' }),
    new MakerSquirrel({ setupExe: 'gg-eval-Setup.exe', ...(windowsSign ? { windowsSign } : {}) }),
    new MakerDeb({
      options: {
        bin: 'gg-eval',
        maintainer: 'Corridor',
        homepage: 'https://github.com/corridor/gg-evals',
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
