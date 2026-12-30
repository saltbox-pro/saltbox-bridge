{# Rendered from a template by formula/salt_local.sls at Bridge deployment
 # (container build and live Master) — versions and SHA-256 hashes are baked
 # in from formula/vars.yaml. This SLS is selected by inventory.sls on
 # GNU/Linux x86_64 minions only, so it intentionally contains no Jinja
 # grains conditions. #}
{% set version = glpi_agent_gnu_linux_version %}
{% set appimage = 'glpi-agent-' ~ version ~ '-x86_64.AppImage' %}
{% set cache_dir = '/var/cache/salt/glpi-agent' %}

Sync Linux inventory modules:
  saltutil.sync_modules:
    - refresh: true

# GLPI Agent AppImage (SBX-1172): cross-distro build installed to
# /opt/saltbox/glpi-agent via the documented manual install (no FUSE
# required, the AppImage content is extracted with --appimage-extract).
# The agent runs in --no-service mode: no daemon, no 62354 port, inventory
# is collected on demand by Salt via inventory.get.
#
# Runtime dependencies:
#   - `libcrypt.so.1`: the perl interpreter inside the AppImage is linked
#     against it (a legacy glibc assumption; libxcrypt is not bundled in
#     the squashfs). Debian 12 / Astra SE 1.7 / ALT p11 ship it via glibc;
#     РЕД ОС 7.3+ provides it only with the libxcrypt-compat package, so
#     the state below installs the package when the library is missing
#     (a libcrypt.so.1 -> .so.2 symlink does NOT work: XCRYPT ABI differs).
#   - old baselines with an ancient glibc may miss symbols — the
#     `glpi-inventory --version` checks in this state are the canary.

# For RHEL-compatible (РЕД ОС 7.3+)
Ensure libcrypt for GLPI Agent:
  pkg.installed:
    - name: libxcrypt-compat
    - refresh: true
    - onlyif: {{ ('! ldconfig -p 2>/dev/null | grep -q "libcrypt\\.so\\.1"') | tojson }}
    - require:
      - saltutil: Sync Linux inventory modules

Download GLPI Agent AppImage:
  file.managed:
    - name: {{ (cache_dir ~ '/' ~ appimage) | tojson }}
    - source: {{ ('salt://dist/glpi-agent/' ~ appimage) | tojson }}
    - source_hash: {{ ('sha256=' ~ glpi_agent_gnu_linux_sha256) | tojson }}
    - mode: 755
    - makedirs: true
    - unless:
      - {{ ('/opt/saltbox/bin/glpi-inventory --version 2>/dev/null | grep -q "v' ~ version ~ '"') | tojson }}
    - require:
      - pkg: Ensure libcrypt for GLPI Agent

# FUSE-less manual install, see install_glpi_agent.sh for the steps
# (extract -> swap -> AppRun --install --no-service).
Install GLPI Agent to /opt/glpi-agent:
  cmd.script:
    - source: salt://inventory/install_glpi_agent.sh
    - args: {{ (appimage ~ ' ' ~ cache_dir) | tojson }}
    - unless:
      - {{ ('/opt/saltbox/bin/glpi-inventory --version 2>/dev/null | grep -q "v' ~ version ~ '"') | tojson }}
    - require:
      - file: Download GLPI Agent AppImage
      - pkg: Ensure libcrypt for GLPI Agent
