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
# /opt/glpi-agent via the documented manual install (no FUSE required, the
# AppImage content is extracted with --appimage-extract). The agent runs in
# --no-service mode: no daemon, no 62354 port, inventory is collected on
# demand by Salt via inventory.get.
#
# TODO(SBX-1172): verify runtime dependencies on the ТЗ target distros and
# turn the relevant items into explicit pre-checks (or pkg.installed):
#   - РЕД ОС 7.3+ / Альт СП, Сервер, Рабочая станция 10+: `libcrypt.so.1`
#     may be missing, install the libxcrypt-compat package;
#   - РЕД ОС 7.3+: the AppImage runtime links against the system glibc, old
#     baselines may miss symbols — `glpi-inventory --version` in the state
#     below is the canary;
#   - libfuse2 is NOT required: the manual install path never mounts the
#     AppImage (only `AppRun --install` from the extracted copy);
#   - Astra Linux SE 1.7+ / CE 2.12+: verify installation and inventory
#     collection end-to-end.
Download GLPI Agent AppImage:
  file.managed:
    - name: {{ (cache_dir ~ '/' ~ appimage) | tojson }}
    - source: {{ ('salt://dist/glpi-agent/' ~ appimage) | tojson }}
    - source_hash: {{ ('sha256=' ~ glpi_agent_gnu_linux_sha256) | tojson }}
    - mode: 755
    - makedirs: true
    - unless:
      - {{ ('/opt/saltbox/bin/glpi-inventory --version 2>/dev/null | grep -q "v' ~ version ~ '"') | tojson }}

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
