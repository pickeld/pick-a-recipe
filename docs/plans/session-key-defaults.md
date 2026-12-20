# Secure Flask session-key defaults

1. Resolve Flask's session key in a focused helper using `config.DATA_DIR` for the authoritative `.flask_secret_key`. Keep explicit nonblank, non-sample settings unchanged and warn without showing ignored samples. Leave JWT keys unchanged. Reject unsafe or invalid authoritative files rather than falling back to a temporary key. On first start, reuse a safely stored legacy generated key if possible, otherwise generate with `secrets.token_hex(32)`. Publish through a private, synced temporary file and atomic no-overwrite link; overlapping starts read the same complete key. Do not follow key-file symlinks or block on FIFOs.
2. Replace deployment sample keys with optional empty defaults, protect key files and temporary artifacts from git and Docker build contexts, and ensure legacy migrations do not preserve sample environment settings or use stale Compose overrides. Document persistent storage and possible one-time sign-in after a key change.
3. Run isolated key, deployment, and ordinary local and mobile WebView authentication tests on Python 3.11. Both native WebViews use Flask's cookie session and can be affected by rotation; JWT keys, bridge and API contracts are unchanged. Management page: not needed because this is a deployment configuration repair, not a new feature or operator control.
4. Check the diff and commit locally for review. Do not access or modify any remote service.

## Changes from the plan

- Used Python 3.11 offline with cached `yt-dlp` 2026.11.23 instead of the project pin (2026.12.12), which was not cached. No tracked dependency was changed; the targeted tests do not depend on downloader behavior.
- The migration helper uses host `python3`, already required for the Portainer API deploy. If the previous container's key cannot be serialized verbatim for both Compose and the API deploy, migration stops and asks the operator to configure it explicitly rather than changing the key.
