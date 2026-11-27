---

# Install Salt.Box Bridge to existing Salt Master and connect to Salt.Box
#

# sudo salt-call --log-evel=info --local state.sls --file-root="$(pwd)" deploy_states.deploy
# Requires Jinja renderer

# TODO Offline install
# pip wheel . --wheel-dir ./wheels/

{% set repo_root = salt['config.get']('file_roots')[saltenv][0] %}
{% set salt_ver = grains['saltversion'] %}
{% set salt_ver_range = pillar.get('salt_version_range', ('3006.9', '3008.5')) %}

# pkg_resource.version_compare since 3001
{% set
  salt_ver_ok =
    salt['pkg_resource.version_compare'](salt_ver, '>=', salt_ver_range[0])
    and salt['pkg_resource.version_compare'](salt_ver, '<=', salt_ver_range[1])
%}

Check Salt version:
  cmd.run:
    - name: echo '{{ salt_ver}}'
  test.configurable_test_state:
    - name: >
        Salt version '{{ salt_ver }}' is in supported range {{ salt_ver_range }}
    - changes: false
    - failhard: true
    - result: {{ salt_ver_ok }}

Install Salt.Box Bridge Python package:
  cmd.run:
    - name: echo '{{ salt_ver}}'
  pip.installed:
    - name: '{{ repo_root }}'
    - bin_env: "{{ grains['pythonexecutable'] }}"


Put Salt.Box Bridge Salt modules: {}

Copy Redis CA: {}

Update Salt Master config: {}

Restart Salt Master: {}
