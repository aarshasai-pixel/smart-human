# Publishing `@arthvit/smart-human-client`

How to build and publish the npm package agent-platform needs, so it can call the insight agent's tools.
Context: `PLATFORM_BUILD_SPEC.md` (§1 F1–F3, §2.6, §8).

Order of work:
1. Steps 1–5 below, done once B1–B5 of the build spec are in place.
2. Then the agent-platform PR (build spec §8).
3. Then the configuration seed (build spec §9).

---

## 0. What the platform expects of the package

agent-platform imports the package as an ES module and uses two named exports (`src/clients/tool-packages.ts`):

| Export | Type | Used for |
|---|---|---|
| `createApiClient({ baseUrl, fetch })` | returns an `openapi-fetch` client | sends the HTTP call (`client.request(method, path, {params, body, headers})`) |
| `apiSpec` | the bundled OpenAPI document as an object | finds each tool's method, path and schemas by `operationId`; builds the model's input schema and checks the response |

Rules the spec must follow:
- **Paths** start with `/v1/`.
- **operationIds** are unique.
- **No `x-legacy-service`.**
- **No `userId` / `user_id` fields:** the user comes in the `gs-user-id` header.
- **Requests and responses:** request bodies are JSON objects, and the 200 response has a JSON schema (`InsightResult`).

---

## 1. Ask first (once)

1. **How the existing clients were built** (build spec Q6). Ask the platform team how the `@arthvit/goodscore-*-client`
   packages were built. If there is a standard tool (for example `gs publish-client` run on a spec), use it instead of
   steps 3–4 below. The result must have the same two exports.
2. **Publishing rights.** You need a GitHub account in the **arthvit** org with permission to publish packages there.
   The `@arthvit` scope belongs to that org.
3. **Where the repo lives.** `smart-human` is under a personal account today (`aarshasai-pixel/smart-human`). GitHub
   Packages links a package to a repository of the same owner. Either:
   - move or mirror the repo to `arthvit/smart-human` (preferred: CI can then publish), or
   - publish by hand from your machine and leave `repository` out of `package.json`; the package can be linked to a
     repo later in its settings.

---

## 2. One-time setup on your machine

1. Node 22 (agent-platform uses 22.24.0) and npm.
2. A GitHub personal access token (classic) with `write:packages` and `read:packages`, authorized for the arthvit org
   (SSO, if the org uses it).
3. Put the token in your **user** `~/.npmrc`. Never put it in the repo:
   ```
   //npm.pkg.github.com/:_authToken=<token>
   @arthvit:registry=https://npm.pkg.github.com
   ```
4. Check access: `npm whoami --registry https://npm.pkg.github.com` prints your GitHub user.

---

## 3. Package layout (in smart-human)

```
clients/js/
  package.json
  index.js        hand-written, 6 lines
  index.d.ts      hand-written
  spec.js         generated: export const apiSpec = {...}
  openapi.json    generated (same content, for people and tools)
  check.mjs       hand-written check, not published
  README.md       what this is, how to regenerate
```

**`package.json`**
```json
{
  "name": "@arthvit/smart-human-client",
  "version": "0.1.0",
  "description": "HTTP client and OpenAPI spec of the smart-human insight agent tools, for agent-platform",
  "type": "module",
  "main": "./index.js",
  "types": "./index.d.ts",
  "exports": { ".": { "types": "./index.d.ts", "import": "./index.js", "default": "./index.js" } },
  "files": ["index.js", "index.d.ts", "spec.js", "openapi.json"],
  "dependencies": { "openapi-fetch": "0.17.0" },
  "publishConfig": { "registry": "https://npm.pkg.github.com" },
  "license": "UNLICENSED"
}
```
- `openapi-fetch` is pinned to `0.17.0`, the version the other `@arthvit` clients use (see agent-platform's
  `pnpm-lock.yaml`).
- Add `"repository": {"type": "git", "url": "git+https://github.com/arthvit/smart-human.git"}` only once the repo is in
  the arthvit org.

**`index.js`**
```js
import createClient from 'openapi-fetch';
import { apiSpec } from './spec.js';

export { apiSpec };

export function createApiClient({ baseUrl, fetch } = {}) {
  return createClient({ baseUrl, fetch });
}
```

**`index.d.ts`**
```ts
import createClient from 'openapi-fetch';

export declare const apiSpec: Record<string, unknown>;
export declare function createApiClient(options: {
  baseUrl: string;
  fetch?: typeof fetch;
}): ReturnType<typeof createClient>;
```

**Generate `spec.js` and `openapi.json`.** The spec generator comes from build spec §2.6. Run from the repo root:
```bash
python -m smart_human.agent.api_spec --version 0.1.0 --out clients/js/openapi.json --js clients/js/spec.js
```
- `--version` must equal the version in `package.json`. The generator writes it into `info.version`.
- `spec.js` is `export const apiSpec = ` followed by the same JSON and `;`.

**`check.mjs`** must pass before every publish:
```js
// node clients/js/check.mjs [baseUrl]  - checks the package as agent-platform will use it
import { apiSpec, createApiClient } from './index.js';

const ops = [];
for (const [path, item] of Object.entries(apiSpec.paths)) {
  for (const [method, op] of Object.entries(item)) {
    if (!op.operationId) continue;
    ops.push(op.operationId);
    if (!path.startsWith('/v1/')) throw new Error(`${op.operationId}: path ${path} not under /v1/`);
    if (method !== 'post') throw new Error(`${op.operationId}: expected POST`);
    const text = JSON.stringify(op);
    if (/"(userId|user_id)"/.test(text)) throw new Error(`${op.operationId}: declares a user field`);
    if (!op.responses?.['200']?.content?.['application/json']?.schema) throw new Error(`${op.operationId}: no 200 JSON schema`);
  }
}
if (new Set(ops).size !== ops.length) throw new Error('duplicate operationId');
if (apiSpec['x-legacy-service']) throw new Error('must not be a legacy service');
console.log(`ok: ${ops.length} operations`);

const baseUrl = process.argv[2];
if (baseUrl) {  // optional live call against a local agent service with TEST01
  const client = createApiClient({ baseUrl });
  const { data, response } = await client.request('post', '/v1/insight/context/get', {
    params: {}, body: {}, headers: { 'gs-user-id': 'TEST01' },
  });
  console.log(response.status, JSON.stringify(data).slice(0, 300));
}
```

---

## 4. Test before publishing

1. **Local agent service with TEST01:**
   ```bash
   APP_ENV=local APP_SERVICE=agent python -m smart_human.api.serve      # or: python -m smart_human.api.agent --port 8090
   ```
2. **Package check:**
   ```bash
   cd clients/js && npm install && node check.mjs http://localhost:8090
   ```
   Expected: `ok: N operations`, then `200 {"context_id": ...}`.
3. **Pack:** `npm pack --dry-run` lists only the four files.
4. **Optional, strongest test: the real platform code, locally.** agent-platform's local stack accepts a spec file
   instead of a published package, outside production:
   ```bash
   # in agent-platform
   TOOL_PACKAGE_SPECS='{"@arthvit/smart-human-client":"<abs path>/smart-human/clients/js/openapi.json"}' \
   TOOL_BASE_URLS='{"@arthvit/smart-human-client":"http://host.docker.internal:8090"}' \
   pnpm local:up
   ```
   Then register one tool and one intent against `http://localhost:8080/v1/config/*` and send a request. This proves the
   platform resolves our operationIds and accepts our responses before anything is published.

---

## 5. Publish

```bash
cd clients/js
npm publish            # goes to https://npm.pkg.github.com because of publishConfig
```

Then, in GitHub, open the package (arthvit org → Packages → `smart-human-client`):
1. **Visibility:** `internal` (or private).
2. **Read access for agent-platform:** under "Manage Actions access", add the `arthvit/agent-platform` repository with
   read access. Its CI installs with the org secret `PKG_READ_TOKEN`; check that this token can read the package
   (`pnpm install` in agent-platform will tell).
3. **Hand-off:** tell me the published version. I continue with the agent-platform PR (build spec §8) and the seed (§9).

**Versioning:**
- A published version can't be overwritten.
- Any change to a path, operationId, request or response schema, or tool description needs a new version (0.1.1,
  0.2.0, …). After a new version:
  1. regenerate `spec.js` and `openapi.json`;
  2. run `check.mjs`;
  3. publish;
  4. bump the version in agent-platform (`package.json` and `pnpm-workspace.yaml` `minimumReleaseAgeExclude`);
  5. deploy the platform.
- **Removing or renaming an operation:** first remove every platform tool that uses it.
- **Backward compatibility:** the platform resolves tools at call time, so a released platform must never point at an
  operationId the new package lacks.

---

## 6. Later: publish from CI

Once the repo is in the arthvit org, add `.github/workflows/publish-client.yml`. It runs on a push to `main` that changes
`clients/js/package.json`'s version, and does:
1. `python -m smart_human.agent.api_spec ...` (with the version from `package.json`);
2. a check that the generated spec equals the committed one, so it fails when someone forgot to regenerate;
3. `node clients/js/check.mjs`;
4. `npm publish`, skipped when the version already exists, with `NODE_AUTH_TOKEN: ${{ secrets.GH_PACKAGES_PUBLISHING_TOKEN }}`.

This matches agent-platform's own release flow (`.github/workflows/release.yml`).

---

## 7. Checklist

- [ ] Platform team asked: client build tool, publishing rights, repo location (§1)
- [ ] `~/.npmrc` token set; `npm whoami` works
- [ ] `clients/js/` created; spec generated at the package version
- [ ] `check.mjs` passes, with a live call to the local service
- [ ] (optional) agent-platform local stack resolves our tools via `TOOL_PACKAGE_SPECS`
- [ ] `npm publish` done; visibility set; agent-platform repo has read access
- [ ] Version sent to me for the platform PR and the seed
