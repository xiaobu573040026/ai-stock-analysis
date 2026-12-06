"""
Simple token-based API authentication package.

Prevents unauthorized access from other local processes by requiring
a Bearer token on all /api/* requests (except exempt paths like health).
The token is auto-generated on first startup and persisted in data/.auth_token.
"""
