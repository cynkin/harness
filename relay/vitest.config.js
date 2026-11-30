import { defineConfig } from "vitest/config";
import { cloudflareTest } from "@cloudflare/vitest-plugin";

export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.toml" },
      miniflare: {
        // short pairing lifetime so the expiry test runs fast
        bindings: { PAIRING_TTL_MS: "1500", MAX_ROOMS: "3", AUTH_TIMEOUT_MS: "1500" },
      },
    }),
  ],
});
