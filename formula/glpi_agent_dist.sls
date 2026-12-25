# Deliver Windows GLPI Agent installers to the Master and keep only the
# current versions. Versions, SHA-256 hashes and the registry URL are read
# from `formula/vars.yaml` (or overridden via pillar).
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
{% set glpi_dist_dir = '/srv/salt_local/win/repo-ng/glpi-agent' %}

{% set specs = [
  {'ver': vars['glpi_agent_windows_x64_version'], 'arch': 'x64', 'sha': vars['glpi_agent_windows_x64_sha256']},
  {'ver': vars['glpi_agent_windows_x86_version'], 'arch': 'x86', 'sha': vars['glpi_agent_windows_x86_sha256']},
] %}

{% set appimage_ver = vars['glpi_agent_gnu_linux_version'] %}
{% set appimage_sha = vars['glpi_agent_gnu_linux_sha256'] %}
{% set appimage_dir = '/srv/salt_local/dist/glpi-agent' %}

{% for spec in specs %}
Download Windows GLPI Agent {{ spec.arch }}:
  file.managed:
    - name: '{{ glpi_dist_dir }}/GLPI-Agent-{{ spec.ver }}-{{ spec.arch }}.msi'
    - source: '{{ glpi_registry_url.rstrip('/') }}/glpi-agent/{{ spec.ver }}/GLPI-Agent-{{ spec.ver }}-{{ spec.arch }}.msi'
    - source_hash: 'sha256={{ spec.sha }}'
    - headers: {{ glpi_headers | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True
{% endfor %}

# Keep only the installers managed above: when versions change, file.managed
# never removes the superseded MSI files, so drop everything else here.
Purge outdated Windows GLPI Agent installers:
  file.directory:
    - name: {{ glpi_dist_dir }}
    - clean: True
    - require:
{% for spec in specs %}
      - file: Download Windows GLPI Agent {{ spec.arch }}
{% endfor %}

# Cross-distro Linux build, installed to /opt/glpi-agent on minions by
# inventory/linux_agent.sls (SBX-1172).
Download Linux GLPI Agent AppImage:
  file.managed:
    - name: '{{ appimage_dir }}/glpi-agent-{{ appimage_ver }}-x86_64.AppImage'
    - source: '{{ glpi_registry_url.rstrip('/') }}/glpi-agent/{{ appimage_ver }}/glpi-agent-{{ appimage_ver }}-x86_64.AppImage'
    - source_hash: 'sha256={{ appimage_sha }}'
    - headers: {{ glpi_headers | json }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

# Keep only the current AppImage, see the MSI purge above.
Purge outdated Linux GLPI Agent AppImages:
  file.directory:
    - name: {{ appimage_dir }}
    - clean: True
    - require:
      - file: Download Linux GLPI Agent AppImage
