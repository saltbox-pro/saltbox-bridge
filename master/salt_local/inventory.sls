{# Evaluated on minions at runtime: selects the agent installer state for
 # the minion kernel and CPU architecture. The selected states contain
 # concrete versions rendered at Bridge deployment time. #}
{% set kernel = grains.kernel.lower() %}
{% set cpuarch = grains.get('cpuarch', '') | lower %}
{% if kernel == 'windows' %}
{% set agent_sls = {
  'amd64':  'inventory.windows_agent',
  'x86_64': 'inventory.windows_agent',
  'x64':    'inventory.windows_agent',
  'x86':    'inventory.windows_agent_x86',
  'i386':   'inventory.windows_agent_x86',
  'i686':   'inventory.windows_agent_x86',
}.get(cpuarch) %}
{% elif cpuarch in ('x86_64', 'amd64') %}
{% set agent_sls = 'inventory.linux_agent' %}
{% else %}
{% set agent_sls = none %}
{% endif %}

{% if agent_sls %}
include:
  - {{ agent_sls }}

Inventory:
  # FIXME: legacy `name:` form may be broken in future
  module.run:  # MUST be in the single form to get return processed on Bridge
    - name: inventory.get
    - only: ''  # TODO parametrize with a pillar
    - exclude: ''
    - require:
      - sls: {{ agent_sls }}
{% else %}
Unsupported inventory architecture:
  test.fail_without_changes:
    - name: {{ ('GLPI Agent has no build for ' ~ kernel ~ ' architecture ' ~ cpuarch ~ ', x86_64/x86 only') | tojson }}
{% endif %}
