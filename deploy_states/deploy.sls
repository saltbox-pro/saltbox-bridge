---

# Install Salt.Box Bridge to existing Salt Master and connect to Salt.Box
#
#
# sudo salt-call \
#   --config-dir="$(mktemp -d)" --log-level=info \
#    --local --file-root="$(pwd)" \
#    state.sls deploy_states.deploy
#
# Requires Jinja renderer

# TODO Offline install
# pip wheel . --wheel-dir ./wheels/

{% set salt_ver = grains['saltversion'] %}
{% set salt_ver_range = pillar.get('salt_version_range', ('3006.9', '3008.5')) %}
{% set sync_dirs = {
  'engines': '/srv/salt_extmod/engines',
  'runners': '/srv/salt_extmod/runners',
  'pillar': '/srv/salt_extmod/pillar',
  'master/salt_master_local': '/srv/salt_master_local',
  'master/salt_local': '/srv/salt_local',
} %}

{% set repo_root = salt['config.get']('file_roots')[saltenv][0] %}

# pkg_resource.version_compare since 3001
{% set
  salt_ver_ok =
    salt['pkg_resource.version_compare'](salt_ver, '>=', salt_ver_range[0])
    and salt['pkg_resource.version_compare'](salt_ver, '<=', salt_ver_range[1])
%}

Check Salt version:
  test.configurable_test_state:
    - name: >
        Salt version '{{ salt_ver }}' is in supported range {{ salt_ver_range }}
    - changes: false
    - failhard: true
    - result: {{ salt_ver_ok }}

Install Salt.Box Bridge Python package:
  pip.installed:
    - name: '{{ repo_root }}'
    - bin_env: "{{ grains['pythonexecutable'] }}"

{% for src, dst in sync_dirs.items() %}
Put Salt.Box Bridge {{ src }}:
  file.recurse:
    - name: '{{ dst }}'
    - source: 'salt://{{ src }}'
    - clean: True
    - user: root
    - group: root
    - dir_mode: 755
    - file_mode: 644
    - makedirs: True
{% endfor %}

Copy Redis CA: {}

Update Salt Master config: {}

Restart Salt Master: {}
