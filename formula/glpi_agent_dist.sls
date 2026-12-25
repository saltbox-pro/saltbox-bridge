# Deliver GLPI Agent distributions to the Master and keep only the current
# versions. Versions, SHA-256 hashes and the registry URL are read from
# `formula/vars.yaml` (or overridden via pillar).
#
# The state is applied:
#   - by the formula (include) and standalone from a repository checkout:
#     state.sls formula.glpi_agent_dist;
#   - on the container image build: salt-call, see Dockerfile.
{% set saltenv = saltenv | default('base') -%}

{% from 'formula/vars_load.j2' import vars with context %}
{% set glpi_registry_url = vars['glpi_agent_registry_url'] %}
{% set glpi_headers = {} %}
{% if vars.get('glpi_agent_registry_token') %}
  {% set glpi_headers = {'PRIVATE-TOKEN': vars['glpi_agent_registry_token']} %}
{% endif %}
{% set glpi_dist_dir = '/srv/salt_local/dist/glpi-agent' %}

{% set specs = [
  {'file': 'GLPI-Agent-%s-x64.zip' | format(vars['glpi_agent_windows_x64_version']),
   'ver': vars['glpi_agent_windows_x64_version'], 'sha': vars['glpi_agent_windows_x64_sha256']},
  {'file': 'GLPI-Agent-%s-x86.zip' | format(vars['glpi_agent_windows_x86_version']),
   'ver': vars['glpi_agent_windows_x86_version'], 'sha': vars['glpi_agent_windows_x86_sha256']},
  {'file': 'glpi-agent-%s-x86_64.AppImage' | format(vars['glpi_agent_gnu_linux_version']),
   'ver': vars['glpi_agent_gnu_linux_version'], 'sha': vars['glpi_agent_gnu_linux_sha256']},
] %}

{% for spec in specs %}
Download GLPI Agent {{ spec.file }}:
  file.managed:
    - name: '{{ glpi_dist_dir }}/{{ spec.file }}'
    - source: '{{ glpi_registry_url.rstrip('/') }}/glpi-agent/{{ spec.ver }}/{{ spec.file }}'
    - source_hash: 'sha256={{ spec.sha }}'
    - headers: {{ glpi_headers | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True
{% endfor %}

# Keep only the distributions managed above: when versions change,
# file.managed never removes the superseded files, so drop everything else.
Purge outdated GLPI Agent distributions:
  file.directory:
    - name: {{ glpi_dist_dir }}
    - clean: True
    - require:
{% for spec in specs %}
      - file: Download GLPI Agent {{ spec.file }}
{% endfor %}
