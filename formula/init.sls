---

# TODO Update README

# Install Salt.Box Bridge to existing Salt Master and connect to Salt.Box
#
# Requirements: Salt Master (supported version). Master must reads standard config
# directory `/etc/salt/`. The best is clean installed Master with no customizations.
#
# Get required CA cert with command in Salt.Box Compose direcory:
#
#   sudo ./bin/sb-compose.sh cp redis-salt:/etc/redis/certs/ca.crt ./redis-ca.crt
#
# Then put the `redis-ca.crt` to root of current repository.
#
# Clear way to apply is to edit `./vars.yaml` file then apply:
# WARN: Paths containing quotes may break configs
#
# sudo salt-call --local \
#   --config-dir="$(mktemp -d)" --log-level=info --file-root='.' \
#   state.sls formula
#

# TODO (a.karmanov): Offline install
# pip wheel . --wheel-dir ./wheels/

{% set repo_root = salt['config.get']('file_roots')[saltenv][0] %}

{# Get values from file #}
{% set _vars_file = salt['pillar.get'](
    'vars_file', '%s/formula/vars.yaml' % repo_root
) %}
{% import_yaml _vars_file as _vars_file_data %}
{# Override vars values with pillars #}
{% set vars = salt['slsutil.merge'](_vars_file_data, pillar) %}
{# Do not use pillar after the next line #}
{% set pillar = None %}

{% set redis_ca_src = vars.get('redis_ca_path', '%s/redis-ca.crt' % repo_root) %}
{% set salt_ver_range = vars.get('salt_version_range', ('3006.9', '3008.5')) %}

{% set redis_ca_dst = '/etc/salt/ssl/redis-ca.crt' -%}
{% set sync_dirs = {
  'engines': '/srv/salt_extmod/engines',
  'runners': '/srv/salt_extmod/runners',
  'pillar': '/srv/salt_extmod/pillar',
  'master/salt_master_local': '/srv/salt_master_local',
  'master/salt_local': '/srv/salt_local',
} %}

{% set salt_ver = grains['saltversion'] %}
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

# SaltStack merges maps and lists from `/etc/salt/master.d/`, it but overrides
# `/etc/salt/master` values. Check no values will be lost after configuring.
{% set usafe_options = [
  'engines',
  'ext_pillar',
  'file_roots',
  'module_dir',
  'schedule',
] %}

# Missing config file is OK in general
# State does not work with non-standard `salt-master --config-dir VALUE`
{% set main_conf = salt['slsutil.renderer'](
  '/etc/salt/master', default_renderer='yaml'
) %}

{% for opt in usafe_options %}
{% set opt_found = opt in main_conf %}
Check {{ opt }} not in main config:
  test.configurable_test_state:
  {% if opt_found %}
    - comment: |
        Option "{{ opt }}" found in "/etc/salt/master" and will be shadowed by Salt.Box config.

        Consider to move "{{ opt }}" to some "/etc/salt/master.d/*.conf" file for proper merging.

        After deploying Salt.Box Bridge check the resulting value with command:

            salt-run config.get {{ opt }}
                                ^{{ '-' * (opt | length - 1) }}
  {% else %}
    - comment: OK
  {% endif %}
    - changes: false
    - failhard: true
    - result: {{ not opt_found }}
{% endfor %}

{% set default_include_val = salt['cmd.run'](
  'salt-run config.get default_include --out=json',
  redirect_stderr=False,
) | load_json %}
# Actually normally must be string, but to check is more safe
{% if default_include_val is string %}
  {% set default_include_val = [default_include_val] | select | list %}
{% endif %}
{% set include_val = salt['cmd.run'](
  'salt-run config.get include --out=json',
  redirect_stderr=False,
) | load_json %}
{% if include_val is string %}
  {% set include_val = [include_val] | select | list %}
{% endif %}
{% set includes = default_include_val + include_val %}
{% set includes_ok = (
  '/etc/salt/master.d/*.conf' in includes
  or 'master.d/*.conf' in includes
) %}
Check Master config includes:
  test.configurable_test_state:
{% if not includes_ok %}
    - comment: |
        Default include "master.d/*.conf" required, but not found.
        Current includes are: {{ includes }}
{% else %}
    - comment: OK
{% endif %}
    - changes: false
    - failhard: true
    - result: {{ includes_ok }}

Install Salt.Box Bridge Python package:
  pip.installed:
    - name: '{{ repo_root }}'
    - bin_env: "{{ grains['pythonexecutable'] }}"
    - failhard: True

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
    - failhard: True
{% endfor %}

Create required directories:
  file.directory:
    - names:
      - '/var/lib/saltbox-bridge/'
    - user: root
    - group: root
    - mode: 755
    - makedirs: True
    - failhard: True

Copy Redis CA certificate:
  file.managed:
    - name: {{ redis_ca_dst | yaml_encode }}
    - source: {{ ('file://' ~ redis_ca_src) | yaml_encode }}
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

Manage Salt.Box specific Master ID:
  file.managed:
    - name: '/etc/salt/master.d/saltbox_master_id.conf'
    - contents: |
        # Salt.Box instance uniq ID for the Master
        saltbox_master_id: {{ vars['saltbox_master_id'] | yaml_dquote }}

        # vi: syn=yaml
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - failhard: True

Update Salt Master config:
  file.managed:
    - name: '/etc/salt/master.d/zz-saltbox.conf'  # zz to be the last
    - source: 'salt:///master/templates/master.conf.j2'
    - template: jinja
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - defaults:
        for_container: False
    - context: {{ vars | json }}
    - failhard: True

Manage Salt.Box Bridge config:
  file.managed:
    - name: '/etc/salt/saltbox'
    - source: 'salt:///master/templates/saltbox.conf.j2'
    - template: jinja
    - user: root
    - group: root
    - mode: 644
    - makedirs: True
    - defaults:
        redis_ssl_ca_cert: {{ redis_ca_dst | yaml_encode }}
        for_container: False
    - context: {{ vars | json }}
    - failhard: True

Restart Salt Master:
  service.running:
    - name: salt-master
    - enable: True
    - failhard: True
  module.run:
    - service.restart:
      - name: salt-master
    - failhard: True
