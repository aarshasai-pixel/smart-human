# Handoff: publish `@arthvit/smart-human-client` and deploy the tool service

**For:** the Cursor session that publishes the package. The owner deploys the service.

**What is already built** (branch `agent-v1`, in smart-human):
- **Tools:** all 33 tools, served over HTTP.
- **Spec:** the generated OpenAPI spec.
- **Package:** the folder is ready in `clients/js/`.
- **Tests:** 84 tests, run on Python 3.14 and 3.12.

**What's left:**
- **Cursor:** publish the package (§2).
- **Owner:** deploy the service (§3).
- **Hand-back:** send Claude the items in §4. Claude then registers everything in agent-platform.

Design: `PLATFORM_BUILD_SPEC.md`. Manual publish steps, if Cursor's tool doesn't cover one: `PUBLISH_CLIENT.md`.

**Rules:**
- **Users:** made-up only (TEST01). The service refuses any user not in `[agent] allowed_users`.
- **Data:** results are masked, and no personal data goes into git or logs.
- **Git:** don't commit unless the owner asks.

---

## 1. What is where

| Piece | Path |
|---|---|
| Route table: tool → operationId → path → platform flags (the one source for the app, the spec and the seed) | `smart_human/agent/service/routes.py` |
| HTTP app: one dispatcher, user from `gs-user-id`, `{error, reason}` answered as 200, idempotency keys | `smart_human/api/agent.py`, `smart_human/agent/service/dispatch.py` |
| Context loading per call (sharded run files, per-process ID tags, T1 index fetched from the store) | `smart_human/agent/service/contexts.py`, `smart_human/agent/context.py` |
| Active context per user (`<runs>/_active/<user>.json`: building → ready → in_review) | `smart_human/agent/service/active.py` |
| The 9 new tools (context, profile loader, area brief, list findings, five code steps) | `smart_human/agent/tools/insight.py` |
| The 24 existing tools (T1–T6, runtime) | `smart_human/agent/tools/*` |
| Trigger: build a user's context, optionally send `insight_user_run` | `smart_human/agent/trigger.py` |
| Spec generator | `smart_human/agent/api_spec.py` |
| **The package** | `clients/js/` (`package.json`, `index.js`, `index.d.ts`, generated `spec.js` + `openapi.json`, `check.mjs`) |
| Tests | `tests/agent/test_service.py` (and the rest of `tests/agent/`) |

The 33 operations by group:

| Group | Tools |
|---|---|
| context | `insightContext`, `insightLoadProfile`, `insightAreaBrief` |
| raw | `t1Facets`, `t1Search`, `t1Get`, `t1Count`, `t1Timeline` |
| profile | `t2Outline`, `t2Section`, `t2Fact`, `t2Changes`, `t2Memory`, `t2CurrentState` |
| calc | `t3Calc`, `t3CalcList`, `t3Get` |
| reference | `t4Lookup`, `t4GetRef` |
| howto | `t5Find`, `t5Get`, `t5Propose` |
| findings | `t6ProposeFinding`, `recordCoverage`, `getFinding`, `listFindings`, `submitVerdict`, `submitMessage` |
| steps | `insightCoverage`, `insightDedupeTier0`, `insightSafetyOrder`, `insightClose`, `insightSend` |

---

## 2. Cursor: publish the package

Run these from the smart-human repo root.

1. **Tests:**
   ```bash
   pip install -r requirements-dev.txt
   python -m pytest -q tests/agent          # expect: 84 passed, 1 skipped
   ```
2. **Regenerate the spec** at the version in `clients/js/package.json` (0.1.0 now):
   ```bash
   python -m smart_human.agent.api_spec --version 0.1.0 --out clients/js/openapi.json --js clients/js/spec.js
   ```
3. **Check the package:**
   ```bash
   cd clients/js && npm install && node check.mjs     # expect: ok: 33 operations, version 0.1.0
   npm pack --dry-run                                  # expect 5 files: index.d.ts, index.js, openapi.json, package.json, spec.js
   ```
4. **Optional live check.** Run it against a local service that has TEST01 built:
   ```bash
   # one terminal (a config with an [agent] section: runs, shared, memory, allowed_users = ["TEST01"], source = "facts_v1:<folder>/{user}")
   APP_ENV=local APP_CONFIG=<that config> python -m smart_human.agent.trigger --user TEST01
   APP_ENV=local APP_CONFIG=<that config> python -m smart_human.api.agent --port 8090
   # another terminal
   cd clients/js && node check.mjs http://127.0.0.1:8090      # expect: 200 {"context_id": ...}
   ```
   Make TEST01 with `python tests/agent/fixtures/make_test_user.py <folder>/TEST01`.
5. **Publish** `@arthvit/smart-human-client@0.1.0` to GitHub Packages (arthvit org) with Cursor's publishing tool. The
   package must keep exactly the two exports `apiSpec` and `createApiClient`; agent-platform uses nothing else. If the
   tool generates its own client from `openapi.json`, check that its output still has those two exports.
6. **Package settings:**
   - visibility internal (or private);
   - give the `arthvit/agent-platform` repository read access (Package settings → Manage Actions access). Its CI
     installs with `PKG_READ_TOKEN`.

A published version can't be replaced. Any change to a path, operationId, schema or tool description needs:
1. a version bump in `package.json`;
2. step 2 again, with the new version;
3. a new publish.

---

## 3. Owner: deploy the service (staging)

- **Image:** the existing smart-human Dockerfile, with `APP_SERVICE=agent` and `APP_ENV=staging`. It runs gunicorn,
  2 processes × 8 threads, timeout 90 s.
- **Config:** add an `[agent]` section to `smart_human/config/staging.toml`. The service refuses to start without
  `runs`, `shared`, `source` and `allowed_users`.
  ```toml
  [agent]
  runs = "gs://<staging-bucket>/agent/runs"
  shared = "gs://<staging-bucket>/agent/shared"
  memory = "<folder on the instance or a mounted volume>"   # file store; firestore not built yet
  llm = "gemini"                                             # T4 lookups and T6 check 5 call Gemini inside smart-human
  allowed_users = ["TEST01"]
  source = "facts_v1:/data/agent-test-users/{user}"          # a local folder in the image or a mounted volume (§5)
  platform_api = "<agent-platform API URL>"                  # for the trigger's --send
  ```
- **Network: required.** agent-platform sends **no credentials**, only `gs-user-id`. Make the service reachable **only
  from agent-platform's activity worker** (internal ingress / same VPC / NetworkPolicy). Don't put Cloud Run IAM in
  front of it: the platform has no token to send.
- **Service account:** read/write on the runs and shared buckets, and Vertex AI user.
- **TEST01's data:** put it at the `source` path. Then build its context once:
  `python -m smart_human.agent.trigger --user TEST01`. It can run as a job against the same buckets.
- **Check:** `GET /healthz` from inside the cluster.

---

## 4. Send back to Claude

1. Package name and published version.
2. The service's staging base URL, as agent-platform's activity worker reaches it.
3. That TEST01 has a ready context in staging (the trigger printed `"status": "built"`).
4. Anything changed from this document.

Claude then:
1. drafts the agent-platform change (`PLATFORM_BUILD_SPEC.md` §8): the dependency, a line in `tool-packages.ts`,
   `TOOL_BASE_URLS`, the limits;
2. writes the seed. It reads each operation's `x-agent-platform` flags from the spec;
3. registers the tools, agents, templates, intents and client in staging, after the owner approves;
4. runs `insight_user_run` for TEST01 end to end.

---

## 5. Known limits (not blockers for publishing)

- **Data source:** `facts_v1` reads a local folder. A `gs://` source isn't built yet, so the service needs the user's
  files on a path it can read.
- **Memory and lock:** both are file-based (`[agent] memory`, `lock`). Firestore backends are still placeholders. With
  several instances, T2 memory reads only what that instance's folder holds. That's fine for TEST01.
- **Unwritten specs:** steps 6–14 have no specs yet, so their tools are simple:
  - coverage gaps, Tier 0 re-checks and the review order are real;
  - dedupe only links findings that share a key;
  - safety and the outbox are not built, and `insight_send` refuses while placeholders are in use.
- **Placeholder files:** the placeholder assets and prompts are still placeholders. The run works, but nothing can be
  sent.
