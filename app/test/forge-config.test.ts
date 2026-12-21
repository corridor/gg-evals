import { describe, expect, it } from 'vitest';
import config from '../forge.config.mjs';

const maker = (name: string) =>
  (config.makers ?? []).find((m) => (m as { name?: string }).name === name) as unknown as {
    config: Record<string, unknown>;
  };

describe('the installers', () => {
  it("give Windows' Apps & features the app's own icon, from the repository", () => {
    const squirrel = maker('squirrel').config;
    expect(squirrel.setupIcon).toMatch(/assets[\\/]icon[\\/]icon\.ico$/);
    expect(squirrel.iconUrl).toBe(
      'https://raw.githubusercontent.com/corridor/gg-evals/master/app/assets/icon/icon.ico',
    );
  });
});
