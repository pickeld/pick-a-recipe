# P2-1 — Native chrome bridge (web and contract)

The web side of native confirm dialogs, menus, selects and theme. Native handlers come in P2-2 (Android) and P2-3 (iOS, deferred by owner decision 2026-12-02).

## Bridge level 2

`contracts/bridge-contract.json` goes to `api_level` 2 (policy ruling 2026-12-02: a wire format change bumps the level even while level 1 is open). The new components carry `"since": 2`; `scripts/gen-bridge.mjs` validates it (1..`api_level`) and emits `COMPONENT_SINCE`. `supportsComponent()` needs the UA `bridge <N>` to reach the component's `since`; a `data-bridge-components` list narrows that further, so an app at bridge 1 never gets them, even if it declares them. No `parity.yaml` rule needs level 2.

The path configuration at level 2 differs from level 1 only in `settings.bridge`. The golden carries level 2. Each bundled copy follows its app's pin in `<app root>/.bridge-level` (Android: 1), so the Android copy stays at `bridge: 1`; P2-2 raises the pin with its handlers.

## Wire

| Request | Reply | Timeout |
| --- | --- | --- |
| `alert.confirm {title, message?, confirmLabel, cancelLabel, destructive}` | `{confirmed: true}` on the confirm button; `{confirmed: false}` on cancel, back or outside tap | 10 min |
| `menu.show {title?, items: [{id, label, section, destructive?, disabled?, checked?, submenu?}]}` | `{id}` of the chosen item; `{id: null}` when dismissed | 10 min |
| `select.show {title?, value?, options: [{value, label, disabled?}]}` | `{value}` of the chosen option; `{value: null}` when dismissed | 10 min |
| `theme.set {appearance: "light" \| "dark"}` | none (fire and forget) | — |

- `send()` takes an optional `{timeoutMs}`; the default stays 5 s. The three dialogs pass `USER_CHOICE_TIMEOUT_MS` (10 minutes). A timeout counts as a dismissal, never as a reason to show the web dialog, since the app may still be showing its own.
- A message that cannot be posted (no transport, a throwing handler) shows the web dialog instead.
- Anything but `confirmed: true` is a cancel. An unknown, disabled or non-string `id`/`value` is a dismissal.
- Menu items with different `section` numbers are separated by a divider. `submenu: true` marks an item that opens more items: when it is chosen, the page sends a second `menu.show` with the item's label as `title`. `checked` is present only on checkable items.
- `theme.set` goes out on load and whenever the theme changes, from every WebView.

## Native requirements (P2-2, P2-3)

- Declare `alert`, `menu`, `select` and `theme` in `data-bridge-components` and report `bridge 2` in the UA only once all four are handled.
- Show a dialog at once over the WebView that asked; reply when it closes, dismissal included. One dialog at a time per WebView: answer a second request while one is showing as dismissed.
- Clear the "dialog showing" state before replying. Menu → confirm (Delete) and menu → submenu send the next request as soon as the reply arrives; if the state is still set, that request is answered as dismissed and Delete never works in the app.
- Destructive confirm buttons and items use the platform's destructive style. Back dismisses the dialog and is not passed to the WebView.
- System bar icons follow what is drawn behind them. On tab, pushed and sheet screens the native window is behind the bars, so the icons follow the native theme and `theme.set` does not change them. Only on a fullscreen route (cook mode), where the page is drawn behind the bars, does the last `theme.set` decide the icons; until one arrives, the native theme decides. Leaving the fullscreen route restores the native icons. Native toolbars keep the native theme. (Android since P3-3; iOS follows the same rule.)
