const { spawnSync } = require("node:child_process");

const operation = process.env.INPUT_OPERATION;
if (!["upload-smoke", "upload-pre", "upload-failure"].includes(operation)) {
  console.log("azure upload: failure (exit 2; category configuration)");
  process.exitCode = 2;
} else {
  const result = spawnSync("python3", ["scripts/ci-azure-command.py", operation], {
    stdio: "inherit",
    timeout: 115000,
  });
  if (result.error || result.signal) {
    console.log("azure upload: failure (exit 1; category internal)");
  }
  process.exitCode = result.error || result.signal ? 1 : result.status;
}
