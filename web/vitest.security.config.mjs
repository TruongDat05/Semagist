import { fileURLToPath } from 'node:url';

// Reuse the extension's installed test runner and jsdom; no new dependency.
export default {
  root: fileURLToPath(new URL('.', import.meta.url)),
  define: { __SEMAGIST_BACKEND_URL__: JSON.stringify('http://127.0.0.1:8000') },
  resolve: {
    alias: { vitest: fileURLToPath(new URL('../extension/node_modules/vitest/dist/index.js', import.meta.url)) },
    dedupe: ['react', 'react-dom'],
  },
  server: { fs: { allow: [fileURLToPath(new URL('..', import.meta.url))] } },
  test: {
    environment: 'jsdom',
    include: ['tests/admin-reauth-dialog.test.tsx'],
    pool: 'forks',
    poolOptions: { forks: { singleFork: true } },
  },
};
