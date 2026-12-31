import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["icon.svg"],
      manifest: {
        name: "יומן ומשחקים",
        short_name: "יומן",
        description: "היומן, המשחקים והצ'אט שלך במקום אחד",
        lang: "he",
        dir: "rtl",
        theme_color: "#101827",
        background_color: "#f5f7fb",
        display: "standalone",
        start_url: "/",
        icons: [
          { src: "/icon.svg", sizes: "any", type: "image/svg+xml", purpose: "any maskable" }
        ]
      }
    })
  ],
  server: { host: "0.0.0.0" }
});
