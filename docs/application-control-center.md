# Control Center application items

An installed application can add shortcuts to Binder's Control Center from its
single bundle `manifest.toml`.

```toml
[[application.control_center_items]]
id = "open-edit"
title = "Edit"
symbol = "pencil"
action = "open-application"
```

The item is declared alongside the bundle's `[package]` and `[application]`
metadata. `id` is local to the registering application and may contain lowercase letters,
digits, and hyphens. `symbol` must name an installed VK Symbols asset. Binder
currently accepts at most eight items from one application.

The `open-application` action activates the registering application when it is
running, or launches it when it is not. Binder does not load application code into
the system panel and does not accept commands, paths, or target bundle IDs from the
registration file.

An item can instead open a compact card inside Control Center:

```toml
[[application.control_center_items]]
id = "status"
title = "Status"
symbol = "info"
action = "show-card"
```

The application publishes the card values at runtime through AppCore and declares
the `control-center.register` capability. Re-publishing replaces the current values.

```rust
ControlCenterItem::register("org.example.app", "status")
    .card(
        ControlCenterCard::new("Status")
            .row("State", "Ready")
            .row("Version", "1.0"),
    )
    .publish()?;
```

Cards are declarative and limited to four compact rows. Binder renders them with
standard ViewKit components; application code is never loaded into the shell.

## Background refresh

Add `refresh = "background"` to a `show-card` declaration to request a fresh
snapshot when the user opens the card. Handle `ControlCenterItem::requested_card()`
before creating a window. Check the local item ID, publish the requested card
and exit. A request only identifies the data to read. It conveys no permission
to change settings. The [example provider](../applications/test.app/src/main.rs)
and its [manifest](../applications/test.app/manifest.toml) implement this flow.

Without this opt-in, the original card action continues to use the running
provider's snapshot or launch the application when no snapshot exists.
The registry survives a provider exit through the installed manifest.
Snapshots live in the workspace service or the current Linux preview session.
They are not durable user preferences.

## Placement

Use Edit, a secondary click or a long press to edit in the panel. Drag candidates
from the side list. Drag a tile to move it, drag its lower corner to resize, or
use the minus control to remove it. During keyboard editing, Tab and Shift+Tab
move selection, arrows move the tile, Shift+arrows resize, Delete removes and
Enter adds a selected candidate. A conflicting drop leaves other tiles in place.
Restore defaults removes the grid override. Status bar pinning is independent.

See [architecture and configuration](development/desktop-architecture.md) for
the on-disk format, trust boundaries and verification paths.
