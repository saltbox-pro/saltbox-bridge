{# Rendered from a template by formula/salt_local.sls at Bridge deployment
 # (container build and live Master) — versions and SHA-256 hashes are baked
 # in from formula/vars.yaml. This SLS is selected by inventory.sls on
 # Windows x86 minions only, so it intentionally contains no Jinja grains
 # conditions. #}
{% set prefix = 'C:\\Program Files\\saltbox\\glpi-agent' %}
{% set zip_file = 'GLPI-Agent-' ~ glpi_agent_windows_x86_version ~ '-x86.zip' %}
{% set cache_zip = 'C:\\Windows\\Temp\\' ~ zip_file %}
{# Skip both states below when the Salt.Box-owned GLPI Agent of the pinned
 # version is already installed (same semantics as the GNU/Linux check). The
 # portable archive does not register any product, so foreign GLPI Agent
 # installations are neither touched nor blocking. #}
{% set version_check = "powershell -NoProfile -Command \"if ((& '" ~ prefix ~ "\\perl\\bin\\glpi-agent.exe' '" ~ prefix ~ "\\perl\\bin\\glpi-inventory' --version) -match 'v" ~ glpi_agent_windows_x86_version ~ "') { exit 0 } else { exit 1 }\"" %}
{% set install_cmd = "powershell -NoProfile -Command \"Remove-Item -Recurse -Force '" ~ prefix ~ "' -ErrorAction SilentlyContinue; Expand-Archive -Force -Path '" ~ cache_zip ~ "' -DestinationPath '" ~ prefix ~ "'\"" %}
Sync Windows inventory modules:
  saltutil.sync_modules:
    - refresh: true

Download GLPI Agent portable:
  file.managed:
    - name: {{ cache_zip | tojson }}
    - source: {{ ('salt://dist/glpi-agent/' ~ zip_file) | tojson }}
    - source_hash: {{ ('sha256=' ~ glpi_agent_windows_x86_sha256) | tojson }}
    - unless:
      - {{ version_check | tojson }}
    - require:
      - saltutil: Sync Windows inventory modules

Install GLPI Agent to the Salt.Box prefix:
  cmd.run:
    - name: {{ install_cmd | tojson }}
    - unless:
      - {{ version_check | tojson }}
    - require:
      - file: Download GLPI Agent portable
