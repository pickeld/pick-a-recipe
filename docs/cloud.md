# Open source and the paid cloud

[← Back to README](../README.md)

Pick-a-Recipe is two things that must stay apart:

| | Open source (this repo) | Paid cloud (private) |
|---|---|---|
| What | The whole app: import, library, planner, shopping, Sous Chef, cook mode, the web app and the mobile apps | Accounts, tenants, the free import and later credits, the operator's management page |
| Licence | MIT, free to self-host, no ads, no billing, no phone-home | Private. It builds on this repo without changing it |
| Where | `pickeld/pick-a-recipe` | `pickeld/pick-a-recipe-cloud` (`par_cloud/`, `admin/`) |
| Run by | You, on your own server | The owner, at pick-a-recipe.com |

The rule that keeps them apart: **this repo never contains cloud code, billing, ads or cloud
secrets, and the private repo never forks this one.** The cloud is this app plus an extension
package that plugs into a few generic seams. With no extension loaded, a self-hosted install behaves
exactly as if the seams did not exist.

## The seams

Everything the cloud needs from this repo is one of these, each with a no-op default:

- **`PAR_EXTENSIONS`** (`ui/extensions.py`): modules listed there are imported at start-up and call
  `init_app(app, hooks)` to add routes and subscribe to hooks. A listed module that fails to load
  stops the server.
- **Hooks** (documented at the top of `ui/extensions.py`): `job.admit` (before a job exists, can refuse),
  `job.measured` (once the length is known, can refuse), `job.ended` (a job finished, may repeat),
  `tenant.resolve` (which tenant owns this account's data).
- **`app.extensions['par']`** (`Services`): `sign_in(sub, username=, email=, is_admin=)` for an
  extension that authenticates people itself, and `features`, reported by `/api/auth/status`
  (`email_auth` makes the login page show the email-code form).
- **`tenancy.py`**: when an extension assigns tenants, each account's kitchen data lives in its own
  folder under `$DATA_DIR/tenants/<id>/` and kitchen code with no tenant chosen fails closed.

A seam must be generic: it names no product, price or provider. If a cloud feature cannot be built
from these, the right move is a new generic seam here, not cloud code.

## How the cloud is built

`ghcr.io/pickeld/pick-a-recipe-cloud` is this app built at a pinned ref plus the `par_cloud` package
(`PAR_EXTENSIONS=par_cloud`). The pinned ref lives in the private repo's workflows. The management
page is a separate service that reads a sanitized snapshot of the cloud's data, never the live
databases.

## Changing something

1. **A seam or anything the cloud calls** (`ui/extensions.py`, `tenancy.py`, the job pipeline hooks,
   `/api/auth/status`): land it here first. Run the private repo's tests against your checkout:
   `PAR_PUBLIC_REPO=/path/to/pick-a-recipe python -m pytest tests admin/server/tests` in
   `pickeld/pick-a-recipe-cloud`. They boot the real app with the cloud extension.
2. **Then bump the pin** in the private repo, in its own PR.
3. **A cloud-only feature** goes in the private repo, built on the seams.
4. **A feature for everyone** goes here; the cloud picks it up on the next bump.
5. Every new feature is also discussed for the management page (see `AGENTS.md`).

Mobile apps talk to whichever server they are pointed at, so the cloud needs no native fork; the
parity rules in `AGENTS.md` apply to anything here that touches them.

## Writing your own extension

Nothing about the seams is private. An `init_app(app, hooks)` module on `PYTHONPATH` and
`PAR_EXTENSIONS=your_module` is enough to add routes, refuse imports (`raise JobRefused(...)`) or
give each account its own data.
