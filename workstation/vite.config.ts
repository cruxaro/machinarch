import { defineConfig } from 'vite';

export default defineConfig({
  base: '/workstation-assets/',
  publicDir: false,
  build: {
    target: 'es2022',
    assetsDir: '',
    assetsInlineLimit: 0,
    sourcemap: false,
    cssMinify: true,
  },
});
