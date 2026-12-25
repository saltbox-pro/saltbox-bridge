# Sync Salt.Box local Salt files to the Master and render templated states.
# glpi_agent.sls (winrepo package definition) is rendered from
# master/salt_local/win/repo-ng/glpi_agent.sls.j2 with values from
# formula/vars.yaml, so versions and hashes live in a single data file.
{% from 'formula/vars_load.j2' import vars with context %}

Render Windows GLPI Agent package definitions:
  file.managed:
    - name: '/srv/salt_local/win/repo-ng/glpi_agent.sls'
    - source: 'salt://master/salt_local/win/repo-ng/glpi_agent.sls.j2'
    - template: jinja
    - defaults:
        glpi_agent_version: {{ vars['glpi_agent_version'] | json }}
        glpi_agent_x86_version: {{ vars['glpi_agent_x86_version'] | json }}
        glpi_agent_sha256: {{ vars['glpi_agent_sha256'] | json }}
        glpi_agent_sha256_x86: {{ vars['glpi_agent_sha256_x86'] | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

# The win/ tree is generated, not synced: the winrepo package definition is
# rendered from glpi_agent.sls.j2 and the installers are delivered by
# formula/glpi_agent_dist.sls. Excluding win/ keeps `clean` away from both.
Put Salt.Box Bridge master/salt_local:
  file.recurse:
    - name: '/srv/salt_local'
    - source: 'salt://master/salt_local'
    - clean: True
    - exclude_pat:
      - 'win'
      - 'win/**'
    - user: root
    - group: root
    - dir_mode: 755
    - file_mode: 644
    - makedirs: True
    - failhard: True
