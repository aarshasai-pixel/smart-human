// node check.mjs [baseUrl]: checks the package the way agent-platform uses it. Not published.
// With a baseUrl (a running service with TEST01's context built), also makes one live call.
import { readFileSync } from 'node:fs';
import { apiSpec, createApiClient } from './index.js';

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'));
const fail = (m) => { console.error(`FAIL: ${m}`); process.exit(1); };
if (apiSpec.info?.version !== pkg.version) fail(`spec version ${apiSpec.info?.version} != package version ${pkg.version}: regenerate spec.js`);
if (apiSpec['x-legacy-service']) fail('must not be a legacy service');
const ops = [];
for (const [path, item] of Object.entries(apiSpec.paths)) {
  for (const [method, op] of Object.entries(item)) {
    if (!op.operationId) continue;
    ops.push(op.operationId);
    if (!path.startsWith('/v1/')) fail(`${op.operationId}: path ${path} not under /v1/`);
    if (method !== 'post') fail(`${op.operationId}: expected POST`);
    if (/"(userId|user_id)"/.test(JSON.stringify(op.requestBody ?? {}))) fail(`${op.operationId}: declares a user field`);
    if (!op.responses?.['200']?.content?.['application/json']?.schema) fail(`${op.operationId}: no 200 JSON schema`);
  }
}
if (new Set(ops).size !== ops.length) fail('duplicate operationId');
const fileSpec = JSON.parse(readFileSync(new URL('./openapi.json', import.meta.url), 'utf8'));
if (JSON.stringify(fileSpec) !== JSON.stringify(apiSpec)) fail('openapi.json and spec.js differ: regenerate both');
if (typeof createApiClient({ baseUrl: 'http://localhost' }).request !== 'function') fail('createApiClient has no request()');
console.log(`ok: ${ops.length} operations, version ${pkg.version}`);

const baseUrl = process.argv[2];
if (baseUrl) {
  const client = createApiClient({ baseUrl });
  const { data, response } = await client.request('post', '/v1/insight/context/get', {
    params: {}, body: {}, headers: { 'gs-user-id': process.env.CHECK_USER ?? 'TEST01' },
  });
  console.log(response.status, JSON.stringify(data).slice(0, 300));
  if (response.status !== 200 || data?.error) fail('live call did not return a context');
}
