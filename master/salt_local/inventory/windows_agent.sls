{# Rendered from a template by formula/salt_local.sls at Bridge deployment
 # (container build and live Master) — versions are baked in from
 # formula/vars.yaml. This SLS is selected by inventory.sls on Windows x64
 # minions only, so it intentionally contains no Jinja grains conditions. #}
{% set bin_dir = 'C:\\Program Files\\saltbox\\glpi-agent\\perl\\bin' %}
{# Skip all the states below when the Salt.Box-owned GLPI Agent of the
 # pinned version is already installed (same semantics as the GNU/Linux
 # unless check). #}
{% set version_check = "powershell -NoProfile -Command \"(& '" ~ bin_dir ~ "\\glpi-agent.exe' '" ~ bin_dir ~ "\\glpi-inventory' --version) -match 'v" ~ glpi_agent_windows_x64_version ~ "'\"" %}
Sync Windows inventory modules:
  saltutil.sync_modules:
    - refresh: true

# pkg.refresh_db is cheap with the single-package Salt.Box winrepo (about
# a second) and runs only when the install states below are not skipped.
Refresh Windows inventory packages:
  module.run:
    - pkg.refresh_db:
      - saltenv: {{ saltenv | default('base') | tojson }}
    - unless:
      - {{ version_check | tojson }}
    - require:
      - saltutil: Sync Windows inventory modules

# Migrate a foreign GLPI Agent (e.g. the vendor-default Program Files
# location): the product is registered under the same name, so win_pkg
# would treat it as installed and skip the re-install into the Salt.Box
# prefix. Remove it when the Salt.Box-owned agent is absent or version
# differs.
Remove foreign GLPI Agent:
  pkg.removed:
    - name: glpi-agent-x64
    - unless:
      - {{ version_check | tojson }}
    - require:
      - module: Refresh Windows inventory packages

Install Windows inventory agent:
  pkg.installed:
    - name: glpi-agent-x64
    - version: {{ glpi_agent_windows_x64_version | tojson }}
    - unless:
      - {{ version_check | tojson }}
    - require:
      - pkg: Remove foreign GLPI Agent
