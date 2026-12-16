import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  base: '/product/',
  // The product site is small enough to serve dependencies directly in local
  // development. This also prevents esbuild from traversing outside the
  // workspace on restricted Windows environments.
  optimizeDeps: {
    noDiscovery: true,
    include: [],
  },
  build: {
    outDir: 'dist/product',
    emptyOutDir: true,
  },
  plugins: [react()],
})
