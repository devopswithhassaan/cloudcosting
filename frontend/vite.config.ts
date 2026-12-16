import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Local Vite and Docker Compose share the repository-root .env file.
  // Only VITE_* variables are exposed to browser code.
  envDir: "..",
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "^/$": {
        target: "http://127.0.0.1:5174",
        rewrite: () => "/product/",
      },
      "^/product(?:/.*)?$": {
        target: "http://127.0.0.1:5174",
      },
    },
  },
});
