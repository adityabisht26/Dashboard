import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// The build goes to ../web, which the backend serves and colcon installs. File names carry no hash, so the
// installed links stay valid when the frontend is built again; the backend tells browsers to ask every time.
// Everything is bundled: no CDN, no web font, nothing fetched from outside the rover.
export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    outDir: '../web',
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        entryFileNames: 'assets/app.js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/[name][extname]',
      },
    },
  },
  server: {
    proxy: {
      '/ws': { target: 'ws://127.0.0.1:8080', ws: true },
      '/api': 'http://127.0.0.1:8080',
    },
  },
  test: { environment: 'node', include: ['src/**/*.test.ts'] },
});
