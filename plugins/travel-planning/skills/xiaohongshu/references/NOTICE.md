# Third-party notice

## xpzouying/xiaohongshu-mcp

Source: <https://github.com/xpzouying/xiaohongshu-mcp>

Pinned release: `v2.5.0` at commit `6583124dfda92312b6bc19a042a6acfae63fe498`

Licensed under the Apache License 2.0; a copy is provided in `LICENSE.upstream`. The plugin distributes local modifications (`search-wait.patch`, `scripts/search_ready.go`, `readonly.patch`, `scripts/readonly_routes.go`) and their regression tests. It replaces whole-page stability waiting with bounded query-specific readiness checks. The search-ready-v2 repair also reports whether the result IDs refreshed after each requested filter change. The search-ready-v3 repair also recognizes a transition from nonempty results to a visible, query-matched empty state after old cards disappear. The search-ready-v4 repair checks the active keyword and visible cards on each filter change, propagates verification and login failures, and captures the final feeds with their refresh evidence. The search-ready-v5 repair distinguishes fine-grained platform challenge signals (`access_frequency`, `access_restricted`, `captcha_visible`, `device_verification`, `security_verification`), removes wildcard CORS and REST write routes, requires loopback-only Bearer authentication generated per start, and restricts MCP tool registration to `check_login_status`, `search_feeds`, and `get_feed_detail`. The full upstream source and browser extension are not vendored.

The installer verifies the pinned source archive and an isolated Go toolchain using the SHA256 values in `upstream.lock.json`, applies the local modification, and builds the server locally. The login binary remains an official, SHA256-verified release asset. Local build manifests record upstream commit, repair fingerprint, Go version and binary SHA256; they are not upstream release signatures. The original server release digests remain in the lock as upstream provenance, not as the digests of repaired builds.

This is an unofficial integration and does not claim that Xiaohongshu endorses or authorizes it.
