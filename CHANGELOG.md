# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [x.x.x] - YYYY-MM-DD

### Added

- Notify Core once when Bridge is ready at startup. On request, report running
  and saved controller settings and the overrides managed by Salt.Box.
- Save Salt Master and Bridge overrides together in
  `/etc/salt/master.d/zzz-saltbox-managed.conf`. Administrators can apply them
  immediately or later by requesting a Salt Master restart from Salt.Box.
  If Salt Master fails to start, restore the configuration manually over SSH.
  Bridge does not roll back changes automatically.
- SaltStack formula in `formula/` for deploying Salt.Box Bridge on an existing
  Salt Master via `salt-call`. Variables are read from `formula/vars.yaml` and
  can be overridden via pillar or a custom `vars_file`. The formula checks for
  conflicting master config options and verifies that `master.d/*.conf` is
  included before installing. See `formula/README.md` for details.
- Inventory supports GLPI Agent.
- Inventory state installs GLPI Agent on Windows clients.

### Changed

- Rename Master option `salt_box_master_id` to `saltbox_master_id` (old name
  works for compatibility).

### Fixed

- External master installation now resolves the bridge checkout and package root,
  stops on sync errors and supports local Salt onedir RPMs on ALT. Generated
  configs use the selected Redis port, protect Redis credentials and enable
  the sync directories required by an external master.
- `core_pillar`: on Core response timeout log a warning and return the error
  in the `_errors` pillar key instead of raising, Salt no longer prints a
  traceback and a critical message for every minion while Core is starting.
  State runs still fail with the pillar error until Core responds.
- `sync_saltbox` state: call the `rsync.rsync` execution module via
  `module.run` and create destination directories with `file.directory`,
  the `rsync.synchronized` state was removed in Salt 3008 and the sync failed
  with `'rsync.synchronized' is not available`.
- `sync_saltbox` state: pass `salt_conf_custom_sync_on` to the pillar, the
  `false` value from `saltbox.conf` was ignored and the Docker-based master
  synced `/srv/salt_custom/` onto itself with `rsync --delete` on every sync,
  which could remove files created in FileBrowser during the sync.
- Delator: subscribe to the master event bus before waiting for the Core
  connection and keep events in the local buffer until Core accepts the master,
  so `salt/minion/<id>/start` events fired on a fresh install are no longer lost
  and `grains.items` jobs are created for every minion.
- Delator: clear the local buffer after sending it to Redis, buffered events
  were sent again on every processed event.
- Delator: import Redis exceptions at runtime, a Redis error raised `NameError`
  instead of buffering the event.

### Removed

- `adopt_existing_master.py` script (stubbed)
- `install_master.sh` script (stubbed)
- Obsolete GPG stuff
- Some unused config options

## [0.4.0] - 2026-10-13

### Added

- `install_master.sh`: interactive installer script for a secondary Salt Master systemd-service.
- `install_evil.sh`: interactive installer script for a Salt Evil Minions systemd-service.
- `adopt_existing_master.py`: script to adopt an already running Salt Master
  into Salt.Box, resolving its existing master ID.
- `ini_manage` Salt execution module and state (ported from Salt 3006.21).
- `monitors` and `printers` inventory categories.

### Changed

- `core_pillar`: lower pillarenv logging from info to debug level.

### Fixed

- `install_master.sh`: fix unbound variable and hide password input.

## [0.3.0] - 2026-07-10

### Added

- Added template synchronization flow via the `sync_templates` bus handler.

### Changed

- Reduced `core_pillar` startup and pillar environment logs from warning to info level.

## [0.2.1] - 2026-05-21

### Added

- Salt keys management: list, accept and delete keys endpoint

### Changed

- Salt version bumped to 3007.13
- Extend Redis channel name with master ID
- Optimize job runner and delator services

### Fixed

- Fix asyncio event loop running in same thread
- Correct os_family grain name and detection by lsb_distrib_id

## [0.2.0] - 2026-04-06

### Added

- Sending message to core about error on run job
- Merge guard policy
- Make custom salt files optionally syncable
- Implement sync macro
- Helper script to rebuild an image
- Git safe.directory for dev

### Changed

- README.md description for `/srv/migrator` dir
- Drop obsolete commit related to sshfs-manager
- Extend sshfs-manager to provide access to all salt top files

### Fixed

- PEP 639
- CI stages
- Remove obsolete `get_gpg.sh`
- core_pillar error handling
- Incorrect dict key in job retry fallback logic
- Refactor Redis pillar loading and add JSON decoding

## [0.1.2] - 2025-12-22

### Added

- GPG generation
- Encrypt secured pillars

### Changed

- Update requirements

### Fixed

- Gathering minions by pillars

## [0.1.1] - 2025-11-15

### Added

- Creating jobs by ZeroMQ
- Optimizations

### Changed

- Move metrics to separate service

## [0.1.0] - 2025-09-29

### Added

- Faststream messages and Salt `job/*/new` events performance test generators.
- `inventory` SaltStack module and state.

### Changed

- Move image to ALT Linux with onedir SaltStack install.
- Replace GitFS with Rsync based synchronization.
- Make Master auth process more reliable.
- Notify Core on sync completion.

## [0.0.1] - 2025-05-16

### Added

- Initial version tag.

<!--
  vi: sw=2
--->
