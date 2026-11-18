import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// En desarrollo, Vite (puerto 5173) reenvía la API y el WebSocket al backend (puerto 8000).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});

//Cambiar 127.0.0.1 por localhost y viceversa