const path = require('node:path');
const { DefaultArtifactClient } = require('@actions/artifact');
async function main() {
  const archive = path.resolve(process.argv[2]);
  const name = process.argv[3];
  if (!archive.endsWith('/artifact.tar') || !/^[A-Za-z0-9_.-]+$/.test(name || '')) {
    throw new Error('Expected a Pages artifact.tar and a valid artifact name');
  }
  const client = new DefaultArtifactClient();
  const result = await client.uploadArtifact(name, [archive], path.dirname(archive), { retentionDays: 1 });
  if (!result.id) throw new Error('Artifact upload returned no ID');
  console.log(`DRIVER_ARTIFACT_ID=${result.id}`);
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
