# Salt.Box Bridge Formula

SaltStack formula to install Salt.Box Bridge on an existing Salt Master and
connect it to Salt.Box.

## Requirements

- Salt Master of a supported version (see the repository `README.md`).
  The master must read the standard config directory `/etc/salt/`.
  The best candidate is a cleanly installed master with no customizations
- Root access on the master host
- The Salt.Box Redis CA certificate (`redis-ca.crt`), usually obtained from
  the Salt.Box Compose directory:

  ```bash
  sudo ./bin/sb-compose.sh cp redis-salt:/etc/redis/certs/ca.crt ./redis-ca.crt
  ```

  Then place `redis-ca.crt` in the repository root (or set
  `redis_ca_path` in `vars.yaml`).

## Quick start

1. Copy `vars.yaml` to `vars_cust.yaml` and fill in the required values
   (see [Configuration](#configuration) below).

> **WARN:** Paths containing quotes may break generated configs.

2. Apply the formula from the repository root:

```bash
sudo salt-call --local \
    --config-dir="$(mktemp -d)" --log-level=info --file-root='.' \
    state.sls formula
```

`--config-dir` value ensures default config.

## Configuration

The formula reads variables from `formula/vars.yaml` by default. Any value
can be overridden in via pillar (including `vars_file` path).

| Variable | Default | Description |
|----------|---------|-------------|
| `saltbox_master_id` | *(required)* | Unique Salt.Box master ID |
| `redis_host` | `localhost` | Salt.Box Redis hostname / address |
| `redis_port` | `6379` | Salt.Box Redis port |
| `redis_username` | `redis` | Redis username |
| `redis_password` | *(required)* | Redis password |
| `redis_ca_path` | `<repo_root>/redis-ca.crt` | Path to Redis CA certificate |
| `salt_conf_server` | `localhost` | Salt.Box sshfs service host |
| `salt_conf_port` | `1022` | Salt.Box sshfs service port |
| `sshfs_server` | `localhost` | sshfs service host |
| `sshfs_port` | `1022` | sshfs service port |
| `glpi_agent_registry_url` | `https://dev.saltbox.pro/api/v4/projects/12/packages/generic` | GitLab Generic Package Registry with Windows GLPI Agent installers |
| `glpi_agent_version` | `1.22` | GLPI Agent version for Windows x64 |
| `glpi_agent_x86_version` | `1.7.3` | GLPI Agent version for Windows x86 |
| `glpi_agent_sha256` | `d8c6dfdd...ba85` | SHA-256 of the Windows x64 MSI installer |
| `glpi_agent_sha256_x86` | `357a51f5...4409` | SHA-256 of the Windows x86 MSI installer |
| `glpi_agent_registry_token` | *(empty)* | Optional GitLab token (`PRIVATE-TOKEN`) if the package registry is private |

> **Attention (maintenance):** GLPI Agent versions, SHA-256 hashes and the
> optional registry access token are all declared in `formula/vars.yaml` in
> this repository — the single place to update when bumping the agent (CI
> reads the same file, the image build renders from it). Do not commit a real
> token: keep the line commented out and pass `glpi_agent_registry_token`
> via pillar on private registries.

The winrepo package definition `win/repo-ng/glpi_agent.sls` is rendered from
`glpi_agent.sls.j2` with these values by `salt_local.sls` — do not edit it on
a master. The `glpi_agent_dist.sls` and `salt_local.sls` states are also
applied on the container image build (see the repository `Dockerfile`).

### Overriding with pillar

Pass any variable via pillar — pillar values take priority over
`vars.yaml`:

```bash
sudo salt-call --local \
  --config-dir="$(mktemp -d)" --log-level=info --file-root='.' \
  state.sls formula \
  pillar='{"saltbox_master_id": "my-master", "redis_password": "secret"}'
```

### Using a custom vars file

Point the formula to a different vars file with the `vars_file` pillar key:

```bash
sudo salt-call --local \
  --config-dir="$(mktemp -d)" --log-level=info --file-root='.' \
  state.sls formula \
  pillar='{"vars_file": "/path/to/my_vars.yaml"}'
```

## What it does

1. Runs fail-fast checks (`formula/checks.sls`): the Salt version is in the
   supported range, no conflicting options (`engines`, `ext_pillar`, `file_roots`,
   `module_dir`, `schedule`) are set in `/etc/salt/master` — SaltStack
   merges maps and lists from `/etc/salt/master.d/`, but overrides
   `/etc/salt/master` values, so those would be shadowed — and that the
   master config includes `/etc/salt/master.d/*.conf`.
2. Installs the Salt.Box Bridge Python package.
3. Applies `glpi_agent_dist.sls` and `salt_local.sls`: renders
   `win/repo-ng/glpi_agent.sls` from the template, syncs local Salt files and
   downloads Windows GLPI Agent MSI installers (x64 and x86) from the
   package registry into `/srv/salt_local/win/repo-ng/glpi-agent/` on the
   master (with SHA-256 check), removes any outdated installers and
   syncs Bridge modules (engines, runners, pillar) and local states into the
   Salt directories (`file.recurse` with `clean: True`; the installer
   directory is excluded from the sync, so it is managed solely by the
   download states). Files are skipped when their SHA-256 already matches.
4. Copies the Redis CA certificate to `/etc/salt/ssl/redis-ca.crt`.
5. Writes `/etc/salt/master.d/saltbox_master_id.conf` with the unique
   master ID.
6. Writes `/etc/salt/master.d/zz-saltbox.conf` with the Bridge master
   settings (the `zz-` prefix ensures it is processed last).
7. Writes `/etc/salt/saltbox` with the Bridge connection details.
8. Restarts the `salt-master` service.

## Files

- `init.sls` — the formula state (includes `checks`, `glpi_agent_dist` and
  `salt_local`)
- `checks.sls` — fail-fast deployment checks
- `glpi_agent_dist.sls` — Windows GLPI Agent installer delivery
- `salt_local.sls` — local Salt files sync + winrepo definition rendering
- `vars_load.j2` — shared `vars.yaml`/pillar loader (map.jinja pattern)
- `vars.yaml` — default variables (all values are obligatory)
