{% if grains.kernel.lower() == 'windows' %}
{% set cpuarch = grains.get('cpuarch', '') | lower %}
{% set arch = {
  'amd64': 'x64',
  'x86_64': 'x64',
  'x64': 'x64',
  'x86': 'x86',
  'i386': 'x86',
  'i686': 'x86',
}.get(cpuarch) %}

Sync Windows inventory modules:
  saltutil.sync_modules:
    - refresh: true

{% if arch in ('x64', 'x86') %}
{% set glpi_version = '1.22' if arch == 'x64' else '1.7.3' %}
Refresh Windows inventory packages:
  module.run:
    - pkg.refresh_db:
      - saltenv: {{ saltenv | tojson }}
    - unless:
      - fun: inventory.agent_present
    - require:
      - saltutil: Sync Windows inventory modules

Install Windows inventory agent:
  pkg.installed:
    - name: glpi-agent-{{ arch }}
    - version: '{{ glpi_version }}'
    - unless:
      - fun: inventory.agent_present
    - require:
      - module: Refresh Windows inventory packages
{% else %}
Unsupported Windows inventory architecture:
  test.fail_without_changes:
    - name: {{ ('GLPI Agent has no Windows installer for architecture ' ~ cpuarch) | tojson }}
    - unless:
      - fun: inventory.agent_present
    - require:
      - saltutil: Sync Windows inventory modules
{% endif %}
{% endif %}
