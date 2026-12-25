# Fail-fast deployment checks. Kept in a dedicated SLS so that the formula
# can run it before any other included state (include list order defines
# execution order).
{% from 'formula/vars_load.j2' import vars with context %}
{% set salt_ver_range = vars.get('salt_version_range', ('3006.9', '3008.5')) %}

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
