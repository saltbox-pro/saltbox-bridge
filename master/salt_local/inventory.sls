{% set is_windows = grains.kernel.lower() == 'windows' %}
{% set agent_sls = 'inventory.windows_agent' if is_windows else 'inventory.linux_agent' %}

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
