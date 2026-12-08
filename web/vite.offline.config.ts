import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";

// Single self-contained HTML. The server swaps the placeholder for the JSON payload.
export default defineConfig({
  plugins: [
    react(),
    viteSingleFile(),
    {
      name: "skillcheck-offline-html",
      transformIndexHtml: {
        order: "pre",
        handler(html) {
          // /favicon.svg would not resolve from a file:// page.
          return html
            .replace(/<link rel="icon"[^>]*>\s*/, "")
            .replace("<body>", '<body>\n    <script id="skillcheck-data" type="application/json">__SKILLCHECK_DATA__</script>');
        },
      },
    },
  ],
  publicDir: false,
  build: {
    outDir: "dist-offline",
    emptyOutDir: true,
  },
});
