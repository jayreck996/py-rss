const path = require('node:path');
const { spawnSync } = require('node:child_process');
const driver = path.resolve(__dirname, '../../scripts/drive_feeds.py');
const result = spawnSync('python', [driver, '--mode', process.env.INPUT_MODE], {
  stdio: 'inherit', env: { ...process.env, ARTIFACT_NODE: process.execPath }
});
if (result.error) console.error(result.error.message);
process.exitCode = result.status ?? 1;
