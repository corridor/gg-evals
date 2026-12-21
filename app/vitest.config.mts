import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    include: ['test/**/*.test.ts'],
    environment: 'node',
    // Read as the build reads it: the shared result's stylesheet goes into the page as text.
    css: { include: [/share\.css/] },
  },
});
