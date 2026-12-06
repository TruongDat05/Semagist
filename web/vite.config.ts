import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: process.env.SEMAGIST_EXTENSION_BUILD === '1' ? './' : '/',
  define: { __SEMAGIST_BACKEND_URL__: JSON.stringify(process.env.BACKEND_URL || 'http://localhost:8000') },
  plugins: [react()],
  resolve: { dedupe: ['react', 'react-dom', 'katex'] },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.BACKEND_URL || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
});
