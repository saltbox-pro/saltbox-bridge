#!/bin/sh
# GLPI Agent AppImage manual install (SBX-1172): FUSE-less extraction,
# swap into /opt/glpi-agent, binding scripts via AppRun --install.
# The agent has no service (--no-service): no daemon, no 62354 port,
# inventory is collected on demand by Salt via inventory.get.
#
# Arguments: <appimage-file-name> <cache-dir>
set -eu

appimage=$1
cache_dir=$2

rm -rf /opt/glpi-agent.new "$cache_dir/squashfs-root"
cd "$cache_dir"
./"$appimage" --appimage-extract
cp -R squashfs-root /opt/glpi-agent.new
rm -rf /opt/glpi-agent.old
if [ -d /opt/glpi-agent ]; then
  mv /opt/glpi-agent /opt/glpi-agent.old
fi
mv /opt/glpi-agent.new /opt/glpi-agent
# Target option is mandatory for the installer; --local is never used
# because the agent has no service (--no-service).
/opt/glpi-agent/AppRun --install --no-service --local=/var/tmp/glpi-agent
rm -rf /opt/glpi-agent.old "$cache_dir/squashfs-root"
