"""Who may call the two APIs: a Google OIDC token (Authorization: Bearer ...) for a set audience, from an allowed
service account. SH_AUTH=none turns the check off (local runs, or when Cloud Run IAM already checks callers).

  facts API    audience SH_FACTS_AUDIENCE, callers SH_FACTS_CALLERS (comma-separated service account emails)
  profile API  audience SH_PROFILE_AUDIENCE (default SH_PROFILE_URL), callers SH_TASKS_SA (the queue's account)
"""

def check(environ, mode, audience, callers):
    """None when allowed, else (http status, reason). mode is settings.auth: oidc, or none (no check)."""
    if mode == "none":
        return None
    h = environ.get("HTTP_AUTHORIZATION", "")
    if not h.startswith("Bearer "):
        return "401 Unauthorized", "missing bearer token"
    allowed = {c.strip() for c in (callers or "").split(",") if c.strip()}
    if not audience or not allowed:
        return "403 Forbidden", "the server has no audience / allowed callers set"
    try:
        import google.auth.transport.requests
        from google.oauth2 import id_token
        claims = id_token.verify_oauth2_token(h[len("Bearer "):], google.auth.transport.requests.Request(), audience)
    except Exception as e:  # noqa: BLE001
        return "401 Unauthorized", f"bad token: {e}"[:200]
    if claims.get("email") not in allowed or not claims.get("email_verified"):
        return "403 Forbidden", "caller is not allowed"
    return None
