{# Rendered from a template by formula/salt_local.sls at Bridge deployment
 # (container build and live Master) — versions are baked in from
 # formula/vars.yaml. This SLS is selected by inventory.sls on Windows x64
 # minions only, so it intentionally contains no Jinja grains conditions. #}
Sync Windows inventory modules:
  saltutil.sync_modules:
    - refresh: true

Refresh Windows inventory packages:
  module.run:
    - pkg.refresh_db:
      - saltenv: {{ saltenv | default('base') | tojson }}
    - unless:
      - fun: inventory.agent_present
    - require:
      - saltutil: Sync Windows inventory modules

Install Windows inventory agent:
  pkg.installed:
    - name: glpi-agent-x64
    - version: {{ glpi_agent_windows_x64_version | tojson }}
    - unless:
      - fun: inventory.agent_present
    - require:
      - module: Refresh Windows inventory packages
