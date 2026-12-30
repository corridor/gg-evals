import { LINKS } from './menu';

const SYSTEMS: Partial<Record<NodeJS.Platform, string>> = {
  darwin: 'macOS',
  win32: 'Windows',
  linux: 'Linux',
};

export interface AppSystem {
  /** The app's own version. */
  version: string;
  platform: NodeJS.Platform;
  /** The system's version. */
  release: string;
  arch: string;
}

/** A new GitHub issue with the app's version and the system in it, and nothing else: the person reads it and sends it. */
export function feedbackUrl({ version, platform, release, arch }: AppSystem): string {
  const system = `${SYSTEMS[platform] ?? platform} ${release} (${arch})`;
  const body = `What happened, or what would you like?\n\n\n\n---\ngg-eval ${version} on ${system}`;
  return `${LINKS.newIssue}?${new URLSearchParams({ body }).toString()}`;
}
