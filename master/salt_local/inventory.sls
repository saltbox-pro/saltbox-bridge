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
{# Architectures without an official GLPI Agent build: distro-package
 # FusionInventory/OCS fallback, see SBX-1172. TODO: drop when GLPI
 # publishes more builds or the park is migrated. #}
{% set agent_sls = 'inventory.linux_agent_fallback' %}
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
    - name: {{ ('GLPI Agent has no installer for Windows architecture ' ~ cpuarch) | tojson }}
{% endif %}
