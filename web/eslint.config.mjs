// ESLint with Next's own rules for React, hooks, accessibility and TypeScript: `npm run lint`
import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // The pages reset their state and load again when the team changes, and read this browser's storage after the
      // first draw. A warning, until they're rewritten without it
      "react-hooks/set-state-in-effect": "warn",
    },
  },
  globalIgnores([".next/**", "next-env.d.ts"]),
]);
