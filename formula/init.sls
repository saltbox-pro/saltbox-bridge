---

# Install Salt.Box Bridge to existing Salt Master and connect to Salt.Box.
# See formula/README.md for requirements, configuration and usage.

# TODO (a.karmanov): Offline install
# pip wheel . --wheel-dir ./wheels/

{% set repo_root = salt['config.get']('file_roots')[saltenv][0] %}

# Include list order defines execution order: checks run before any writes.
include:
  - formula.checks
  - formula.glpi_agent_dist
  - formula.salt_local

{% from 'formula/vars_load.j2' import vars with context %}
{# Do not use pillar after the next line #}
{% set pillar = None %}

{% set redis_ca_src = vars.get('redis_ca_path', '%s/redis-ca.crt' % repo_root) %}

{% set redis_ca_dst = '/etc/salt/ssl/redis-ca.crt' -%}
{% set sync_dirs = {
  'engines': '/srv/salt_extmod/engines',
  'runners': '/srv/salt_extmod/runners',
  'pillar': '/srv/salt_extmod/pillar',
  'master/salt_master_local': '/srv/salt_master_local',
} %}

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
