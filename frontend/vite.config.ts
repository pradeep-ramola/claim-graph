import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // The bundled sample investigation lives in the repository's examples/ folder.
    fs: { allow: [".."] },
  },
  preview: {
    port: 4173,
    strictPort: true,
  },
});
