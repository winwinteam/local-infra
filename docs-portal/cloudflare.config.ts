import { defineConfig } from "cf/config";

export default defineConfig({
  worker: {
    name: "local-infra-docs",
    compatibilityDate: "2026-12-26",
    assets: {
      htmlHandling: "auto-trailing-slash",
      notFoundHandling: "404-page",
    },
    observability: {
      enabled: true,
      traces: {
        enabled: true,
      },
    },
  },
});
