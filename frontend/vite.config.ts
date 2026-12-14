import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

// Tells the service worker which files make up this version of the app, so it
// can save them all when it installs. The build id comes from their contents:
// any change makes a new version, and a new version replaces the old whole.
function offlineShell(): Plugin {
  let outDir = "";
  return {
    name: "offline-shell",
    apply: "build",
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      const files: string[] = [];
      const walk = (dir: string) => {
        for (const name of readdirSync(dir)) {
          const full = join(dir, name);
          if (statSync(full).isDirectory()) walk(full);
          else files.push(relative(outDir, full).replaceAll("\\", "/"));
        }
      };
      walk(outDir);
      // data/ arrives after the build; the worker and the reset page are not part of the app.
      const shell = files
        .filter((f) => !f.startsWith("data/") && f !== "sw.js" && f !== "reset.html")
        .sort();
      const hash = createHash("sha1");
      for (const f of shell) hash.update(f).update(readFileSync(join(outDir, f)));
      const path = join(outDir, "sw.js");
      const source = readFileSync(path, "utf8");
      const out = source
        .replace(/\/\*BUILD\*\/\s*"dev"/, JSON.stringify(hash.digest("hex").slice(0, 12)))
        .replace(/\/\*SHELL\*\/\s*\[\]/, JSON.stringify(shell));
      if (out === source) throw new Error("sw.js has no build markers to fill in");
      writeFileSync(path, out);
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  return {
    plugins: [react(), offlineShell()],
    base: env.VITE_BASE_PATH || "/",
    server: {
      proxy: {
        "/api": "http://localhost:8001",
      },
    },
  };
});
