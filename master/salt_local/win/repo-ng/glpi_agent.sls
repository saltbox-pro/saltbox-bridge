glpi-agent-x64:
  '1.22':
    full_name: GLPI Agent 1.22
    installer: salt://win/repo-ng/glpi-agent/GLPI-Agent-1.22-x64.msi
    source_hash: sha256=d8c6dfdd2a6a7a59df0b84ae848300e7602c4bdf8c6cdc30edceefbc6844ba85
    msiexec: true
    install_flags: /qn /norestart NO_HTTPD=1 ADD_FIREWALL_EXCEPTION=0 EXECMODE=3 RUNNOW=0 AGENTMONITOR=0
    uninstall_flags: /qn /norestart

glpi-agent-x86:
  '1.7.3':
    full_name: GLPI Agent 1.7.3
    installer: salt://win/repo-ng/glpi-agent/GLPI-Agent-1.7.3-x86.msi
    source_hash: sha256=357a51f5c0ea8f7d844b774d2960862b0b4652fb50e1b957323a3482c3564409
    msiexec: true
    install_flags: /qn /norestart NO_HTTPD=1 ADD_FIREWALL_EXCEPTION=0 EXECMODE=3 RUNNOW=0 AGENTMONITOR=0
    uninstall_flags: /qn /norestart
