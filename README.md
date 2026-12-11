# BetterConnections 0.1.2 (experimental)

A dependency-free Paper plugin for automatic extra horizontal connections between vanilla fences, glass panes, walls and bars. No resource pack, client mod or player command required. Target: Paper 26.3, Java 25. This is an experimental release, not a production-certified build.

## Install / update

Make a normal server backup first. Disable other block-connection plugins or datapacks during testing.

```bash
git clone https://github.com/MollyMillionsDB/mc-betterConnections.git
cd mc-betterConnections
./install.sh --plugins-dir /path/to/server/plugins --world testworld
```

The installer builds from the checked-out source, runs automated tests, and installs the JAR. It uses Docker (Java 25/Maven, limited to 1 CPU and 1 GiB) if available, otherwise local Maven with Java 25. It does not stop or restart the server. First install requires a normal restart. The world option only seeds the configuration if it does not exist; without it, no worlds are enabled.

For subsequent updates:

```bash
git pull --ff-only
./install.sh --plugins-dir /path/to/server/plugins
```

The current JAR and configuration are backed up in the checkout's ignored `.backups/` directory, and the replacement is placed in Paper's `plugins/update/` directory, preserving the active filename. It activates on the next normal restart. If your server uses a different Bukkit update-folder, pass `--update-folder NAME`. Do not replace active JARs or use global plugin reloaders. To roll back, stage the backed-up JAR in the same update directory and restart. A failed build never stages a replacement.

## Configuring without restarting

Edit `plugins/BetterConnections/config.yml`. Add exact Bukkit world names to `worlds`; an empty list disables all worlds and "*" enables every world. Then run `/betterconnections reload` (or `/bc reload`) and `/bc status` as an operator or from console. An invalid reload leaves the last valid settings active. This reloads configuration only, not Java code. Changes apply to subsequent local block updates; it does not automatically undo existing connections. Status lists enabled and disabled loaded worlds, plus configured worlds that are not loaded.

For example, to keep a test world active while a survival world remains disabled:

```yaml
worlds:
  - testworld
```

Only after testing and backing up, explicitly add the survival world's exact name and run `/bc reload`. Other worlds (including separate Nether and End worlds) remain disabled unless listed. Avoid the wildcard for staged adoption. The installer preserves existing settings across upgrades.

## Recovery

World changes are saved as vanilla block states, not custom block types or custom world formats. Removing a world from the allowlist or uninstalling the plugin stops further plugin edits but does not restore all existing states. Subsequent vanilla neighbor updates may normalize these. A JAR rollback is not a world rollback.

Before enabling a production world, save and verify a full server backup and keep a copy outside your automatic retention directory. Later snapshots can contain changes made by the plugin; they do not rewrite older archives. A full restore from the pre-activation snapshot restores the prior state but loses later gameplay progress. For local visual or collision issues, disable the affected world first and investigate targeted repairs before restoring the complete server.

## Offline connection recovery and uninstall (experimental)

The Python recovery utility does not require Paper, Java or a Minecraft server to start. It scans Java Anvil terrain region files for the exact extra connection pairs supported by this plugin. It checks each saved block against the neighbor on the connected side, including across chunk/region boundaries. For fences, panes and bars, it changes only the matching direction to `false`; for walls, it changes that direction to `none`. It never removes blocks, changes block IDs, or rewrites player data or entity files. It cannot distinguish an identical connection made by another tool (for example a debug stick), so those connections are also eligible for repair.

**Always stop the server and make a full world backup first.** Linux and Python 3.10+ are required, with no external Python dependencies. The utility checks the world's session lock and refuses to proceed if held. Test against a copy of the complete world before applying to the live world. Run as the normal server-data owner.

Scan a specific dimension on a copy or stopped server, optionally printing exact coordinates:

```bash
python3 tools/recover_connections.py --world /path/to/data/world --dimension minecraft:testworld --verbose
```

By default this is a dry run and changes no region files. To apply, specify a separate backup directory (not within the world or plugins):

```bash
python3 tools/recover_connections.py --world /path/to/data/world --dimension minecraft:testworld \
  --apply --backup-dir /path/to/recovery-backups
```

Omit `--dimension` to scan all dimensions in the world root. The tool stages all repaired regions before publication, preserves originals and an explicit file manifest, and attempts rollback if a write fails. The archive is a safety copy of changed region files, not a substitute for a full backup. Multi-file publication is not crash-atomic; if interrupted, keep the server stopped and use the manifest to restore the original files before retrying. Do not mix originals from different recovery runs.

To permanently uninstall from the Docker server, first stop the container normally, then:

```bash
# Preview all dimensions and the JARs to archive.
./uninstall.sh --data-dir /path/to/data --container minecraft-server
# Apply only after reviewing the preview.
./uninstall.sh --data-dir /path/to/data --container minecraft-server \
  --apply --backup-dir /path/to/recovery-backups
```

The wrapper also verifies Docker reports the container stopped. It repairs matching connections throughout all dimensions, then archives active and staged BetterConnections JARs so the plugin cannot immediately recreate the changes. It leaves the configuration in place; reset the world allowlist before any reinstall. It does not restart the server. For a test confined to a single world, disable that world in the plugin config and use the standalone command instead.

Supported chunk formats: modern Java Anvil (DataVersion 2860 through 5023, including 26.3's string/default-state and heterogeneous compound palettes), gzip/zlib/uncompressed chunk records, including the 26.1+ dimensions directory. Unsupported versions, external chunks, LZ4/custom compression and malformed regions abort rather than guessing. Existing connected faces with no saved neighbor chunk are counted but left unchanged. This is a targeted reversal of matching non-vanilla connections, not a general block-corruption fixer. It does not automatically repair orphaned connections facing a different block or air. Any future game format or changed vanilla connection rules require revalidation before use.

The recovery tests exercise synthetic Anvil fixtures, including cross-region repairs, shared and uniform palettes, packed-index width changes, unchanged chunk bytes, pre-write rejection and JAR archival. Actual Paper 26.3 save-file and in-game validation remains necessary before production use.

## Scope

- Both sides of an extra connection are repaired after regular placement or neighbor updates, using existing vanilla block data.
- Supports wooden and Nether brick fences against panes, walls and iron/copper bars; mixed wooden/Nether brick fences.
- Vanilla connections remain untouched, and neither block types nor waterlogging are changed.
- No world scans, synchronous chunk loads, external services or scheduled world-wide searches. A bounded, deduplicated local queue runs on the main server thread; the per-tick budget can be configured.
- Existing builds are not bulk-converted: place/break a relevant adjacent block to trigger a local update.
- The plugin relies on standard physics events; unusual changes by other plugins, unloaded chunk boundaries, pistons and bulk operations are not yet runtime-verified. A chunk may need a fresh local update after loading. It does not cancel physics events or force chunk loading.
- Disabling/removing the plugin does not mass-revert changed block states. Subsequent normal neighbor updates should restore vanilla connections where applicable. Keep the backup for exact restoration.
- Normal building requires no permission; administrative commands require `betterconnections.admin` (operator by default).

## Test in an isolated world before enabling survival

- Place a fence and pane adjacent, then reverse placement order. Both should extend toward each other.
- Repeat on north/south and east/west axes, with stained panes, stone walls, iron bars, copper bars, and mixed wooden/Nether fences.
- Break each side; check the remaining block loses the arm toward air. Replace to verify reconnection.
- Place/remove other blocks alongside the structure; ensure connections are repaired and ordinary fence connections are unaffected.
- Check fence gates, waterlogged panes, and redstone around the build; verify no side effects.
- Walk away and return, restart the server, and check persistence. Test near chunk boundaries. Test a piston and an explosion separately.
- Check logs and server TPS/MSPT while building.
- Turn a rule off and run the plugin reload command; test fresh blocks. Existing edits may remain until a normal block update.
- Do not use in production until these checks pass. No automatic migration or world deletion.

## Build from source

Java 25 and Maven 3.9+:

```sh
mvn clean verify
```

Output: `target/better-connections-0.1.2.jar`.
The unit tests check the allowed connection matrix and independent configuration switches; they do not simulate actual Paper world physics.
