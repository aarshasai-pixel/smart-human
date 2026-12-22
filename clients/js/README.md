# @arthvit/smart-human-client

The HTTP contract of the smart-human insight agent's tool service, packaged the way agent-platform loads tool
providers. It has two exports:
- `apiSpec`: the OpenAPI document;
- `createApiClient({ baseUrl, fetch })`: an `openapi-fetch` client.

There is no Python in here. The service itself is `smart_human/api/agent.py` (`APP_SERVICE=agent`).

`spec.js` and `openapi.json` are **generated**; don't edit them. To regenerate them, run this from the repo root, with
the version from `package.json`:

```bash
python -m smart_human.agent.api_spec --version 0.2.0 --out clients/js/openapi.json --js clients/js/spec.js
```

Check before publishing:

```bash
cd clients/js && npm install && node check.mjs                          # the rules agent-platform relies on
node check.mjs http://127.0.0.1:8090                                    # plus one live call (TEST01 context built)
npm pack --dry-run                                                      # 5 files: index.js, index.d.ts, spec.js, openapi.json, package.json
```

The full steps are in `docs/agent-v1/CURSOR_HANDOFF.md`.

Any change to a path, operationId, schema or tool description needs a new version, a regenerated spec, and a
version bump in agent-platform.
