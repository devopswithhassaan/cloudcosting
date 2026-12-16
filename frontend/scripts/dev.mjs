import { spawn, spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const frontendDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const productDir = resolve(frontendDir, "product");
const npmCommand = process.platform === "win32" ? "npm.cmd" : "npm";

if (!existsSync(resolve(productDir, "node_modules"))) {
  console.error(
    "Product-page dependencies are missing. Run `npm --prefix product ci` once, then retry `npm run dev`.",
  );
  process.exit(1);
}

console.log("Building the local product homepage...");
const productBuild = spawnSync(npmCommand, ["run", "build"], {
  cwd: productDir,
  stdio: "inherit",
});
if (productBuild.status !== 0) {
  process.exit(productBuild.status ?? 1);
}

const children = [
  spawn(npmCommand, ["run", "dev:app"], {
    cwd: frontendDir,
    stdio: "inherit",
  }),
  spawn(
    npmCommand,
    ["run", "preview", "--", "--host", "127.0.0.1", "--port", "5174", "--strictPort"],
    {
      cwd: productDir,
      stdio: "inherit",
    },
  ),
];

let shuttingDown = false;

function stopAll(signal = "SIGTERM") {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) {
    if (!child.killed) child.kill(signal);
  }
}

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => stopAll(signal));
}

for (const child of children) {
  child.on("error", (error) => {
    console.error(`Development server failed to start: ${error.message}`);
    stopAll();
    process.exitCode = 1;
  });
  child.on("exit", (code, signal) => {
    if (shuttingDown) return;
    if (code !== 0) {
      console.error(
        `A development server stopped unexpectedly (${signal ?? `exit code ${code}`}).`,
      );
      stopAll();
      process.exitCode = code ?? 1;
    }
  });
}
