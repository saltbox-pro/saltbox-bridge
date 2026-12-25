# Sync Salt.Box local Salt files to the Master and render templated states.
# glpi_agent.sls (winrepo package definition) and the GLPI Agent installer
# states (inventory/linux_agent.sls, inventory/windows_agent.sls,
# inventory/windows_agent_x86.sls) are rendered with concrete versions and
# SHA-256 hashes from formula/vars.yaml, so they live in a single data file.
# The installer states intentionally contain no Jinja grains conditions:
# they are selected per kernel/architecture by inventory.sls at minion
# runtime.
{% from 'formula/vars_load.j2' import vars with context %}

{% set agent_state_defaults = {
  'glpi_agent_gnu_linux_version': vars['glpi_agent_gnu_linux_version'],
  'glpi_agent_gnu_linux_sha256': vars['glpi_agent_gnu_linux_sha256'],
  'glpi_agent_windows_x64_version': vars['glpi_agent_windows_x64_version'],
  'glpi_agent_windows_x86_version': vars['glpi_agent_windows_x86_version'],
} %}

Render Windows GLPI Agent package definitions:
  file.managed:
    - name: '/srv/salt_local/win/repo-ng/glpi_agent.sls'
    - source: 'salt://master/salt_local/win/repo-ng/glpi_agent.sls.j2'
    - template: jinja
    - defaults:
        glpi_agent_windows_x64_version: {{ vars['glpi_agent_windows_x64_version'] | json }}
        glpi_agent_windows_x86_version: {{ vars['glpi_agent_windows_x86_version'] | json }}
        glpi_agent_windows_x64_sha256: {{ vars['glpi_agent_windows_x64_sha256'] | json }}
        glpi_agent_windows_x86_sha256: {{ vars['glpi_agent_windows_x86_sha256'] | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

{% for state_name in ('linux_agent', 'windows_agent', 'windows_agent_x86') %}
Render GLPI Agent installer state {{ state_name }}:
  file.managed:
    - name: {{ ('/srv/salt_local/inventory/' ~ state_name ~ '.sls') | tojson }}
    - source: {{ ('salt://master/salt_local/inventory/' ~ state_name ~ '.sls') | tojson }}
    - template: jinja
    - defaults: {{ agent_state_defaults | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

{% endfor %}
# The win/ tree is generated, not synced: the winrepo package definition is
# rendered from glpi_agent.sls.j2 and the installers are delivered by
# formula/glpi_agent_dist.sls. The dist/ tree holds GLPI Agent distributions
# downloaded by formula/glpi_agent_dist.sls. The rendered inventory/
# linux_agent.sls, windows_agent.sls and windows_agent_x86.sls contain
# concrete versions (see above). Excluding them keeps `clean` away from all
# generated content.
Put Salt.Box Bridge master/salt_local:
  file.recurse:
    - name: '/srv/salt_local'
    - source: 'salt://master/salt_local'
    - clean: True
    - exclude_pat:
      - 'win'
      - 'win/**'
      - 'dist'
      - 'dist/**'
      - 'inventory/linux_agent.sls'
      - 'inventory/windows_agent.sls'
      - 'inventory/windows_agent_x86.sls'
    - user: root
    - group: root
    - dir_mode: 755
    - file_mode: 644
    - makedirs: True
    - failhard: True
