import { defineConfig } from "vite";

export default defineConfig({
  // ESBuild compile TSX sans dépendance à un runtime serveur.
  plugins: [],
  server: {
    host: "0.0.0.0",
    port: 3000,
    hmr: {
      protocol: "ws",
      host: "localhost",
      clientPort: 8080,
      path: "/__vite_hmr",
    },
    watch: {
      usePolling: true,
      interval: 300,
      ignored: ["**/node_modules/**", "**/.git/**", "**/dist/**"],
    },
  },
});
