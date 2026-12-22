"""The insight agent as an HTTP tool service for agent-platform (docs/agent-v1/PLATFORM_BUILD_SPEC.md §2).

  routes.py    the route table: tool -> operationId -> path -> platform flags (one table for the app, the spec and the seed)
  active.py    the user's active context pointer (<runs>/_active/<user>.json): one context per user (A9)
  contexts.py  loads a context (a stored Run) for a call, in sharded mode, cached per process
  dispatch.py  one request -> (HTTP status, JSON body); the WSGI app is smart_human/api/agent.py
"""
