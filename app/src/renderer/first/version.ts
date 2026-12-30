export const FIRST_VERSIONS = ['a', 'b', 'c'] as const;
export type FirstVersion = (typeof FIRST_VERSIONS)[number];

export const versionFrom = (search: string, env?: string): FirstVersion | null => {
  const asked = new URLSearchParams(search).get('first') ?? env;
  return FIRST_VERSIONS.find((v) => v === asked) ?? null;
};

/**
 * Which of the three first screens to show, or null for the one there is now. Only in a development build: ?first=a in
 * the page's address, or VITE_FIRST=a npm start.
 */
export const firstVersion: FirstVersion | null = import.meta.env.DEV
  ? versionFrom(
      typeof location === 'undefined' ? '' : location.search,
      import.meta.env.VITE_FIRST as string | undefined,
    )
  : null;
