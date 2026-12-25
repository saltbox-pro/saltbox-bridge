#!/bin/sh
# GLPI Agent AppImage manual install (SBX-1172): FUSE-less extraction and
# swap into the Salt.Box-owned prefix, binding scripts via
# `AppRun --install --no-service --installpath`.
# The agent has no service (--no-service): no daemon, no 62354 port,
# inventory is collected on demand by Salt via inventory.get.
#
# Arguments: <appimage-file-name> <cache-dir>
set -eu

appimage=$1
cache_dir=$2

app_dir=/opt/saltbox/glpi-agent
bin_dir=/opt/saltbox/bin

mkdir -p "$bin_dir"
rm -rf "$app_dir.new" "$cache_dir/squashfs-root"
cd "$cache_dir"
./"$appimage" --appimage-extract
cp -R squashfs-root "$app_dir.new"
rm -rf "$app_dir.old"
if [ -d "$app_dir" ]; then
  mv "$app_dir" "$app_dir.old"
fi
mv "$app_dir.new" "$app_dir"
# Target option is mandatory for the installer; --local is never used
# because the agent has no service (--no-service).
"$app_dir/AppRun" --install --no-service --local=/var/tmp/glpi-agent --installpath="$bin_dir"
rm -rf "$app_dir.old" "$cache_dir/squashfs-root"
