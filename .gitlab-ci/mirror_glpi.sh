#!/bin/sh
# Mirror official GLPI Agent distributions into the project GitLab
# Generic Package Registry with SHA-256 verification:
#   - Windows installers (MSI, consumed via winrepo-ng);
#   - Linux AppImage (cross-distro, installed to /opt/glpi-agent on minions).
#
# Required environment:
#   CI_API_V4_URL, CI_PROJECT_ID, CI_JOB_TOKEN - GitLab API access
# Versions and SHA-256 hashes are read from formula/vars.yaml (yq),
# no extra environment is required.
#
# When the required package version is already present in the registry,
# the distribution file is NOT downloaded: the checksum is compared against
# the registry metadata (Packages API). Checksum mismatch aborts the script.

set -eu
# Versions and SHA-256 hashes: single source of truth is formula/vars.yaml
# (parsed with yq, see .gitlab-ci.yml before_script).
_glpi_vars="${CI_PROJECT_DIR:-.}/formula/vars.yaml"
GLPI_AGENT_WINDOWS_X64_VERSION=$(yq eval --exit-status '.glpi_agent_windows_x64_version' "$_glpi_vars")
GLPI_AGENT_WINDOWS_X86_VERSION=$(yq eval --exit-status '.glpi_agent_windows_x86_version' "$_glpi_vars")
GLPI_AGENT_WINDOWS_X64_SHA256=$(yq eval --exit-status '.glpi_agent_windows_x64_sha256' "$_glpi_vars")
GLPI_AGENT_WINDOWS_X86_SHA256=$(yq eval --exit-status '.glpi_agent_windows_x86_sha256' "$_glpi_vars")
GLPI_AGENT_GNU_LINUX_VERSION=$(yq eval --exit-status '.glpi_agent_gnu_linux_version' "$_glpi_vars")
GLPI_AGENT_GNU_LINUX_SHA256=$(yq eval --exit-status '.glpi_agent_gnu_linux_sha256' "$_glpi_vars")
export GLPI_AGENT_WINDOWS_X64_VERSION GLPI_AGENT_WINDOWS_X86_VERSION
export GLPI_AGENT_WINDOWS_X64_SHA256 GLPI_AGENT_WINDOWS_X86_SHA256
export GLPI_AGENT_GNU_LINUX_VERSION GLPI_AGENT_GNU_LINUX_SHA256


fail() {
  printf 'mirror_glpi: %s\n' "$1" >&2
  exit 1
}


# Return the registry SHA-256 of the package file or empty string when the
# package version or the file is not present in the registry.
registry_file_sha() {
  ver=$1
  file=$2

  pkg_list=
  if ! pkg_list=$(curl -fsS --header "JOB-TOKEN: ${CI_JOB_TOKEN}" \
      "${CI_API_V4_URL}/projects/${CI_PROJECT_ID}/packages?package_type=generic&package_name=glpi-agent&package_version=${ver}")
  then
    fail "failed to query packages API for glpi-agent ${ver}"
  fi

  pkg_id=$(printf '%s' "${pkg_list}" | yq eval -r '.[0].id // ""')
  [ -n "${pkg_id}" ] || {
    printf '%s' ''
    return 0
  }

  pkg_files=
  if ! pkg_files=$(curl -fsS --header "JOB-TOKEN: ${CI_JOB_TOKEN}" \
      "${CI_API_V4_URL}/projects/${CI_PROJECT_ID}/packages/${pkg_id}/package_files")
  then
    fail "failed to query package files for glpi-agent ${ver}"
  fi

  printf '%s' "${pkg_files}" | file_name="${file}" yq eval -r \
    '.[] | select(.file_name == strenv(file_name)) | .file_sha256' | head -n 1
}


mirror_agent() {
  ver=$1
  arch=$2
  sha=$3
  file="GLPI-Agent-${ver}-${arch}.msi"
  pkg_url="${CI_API_V4_URL}/projects/${CI_PROJECT_ID}/packages/generic/glpi-agent/${ver}/${file}"

  reg_sha=$(registry_file_sha "${ver}" "${file}")
  if [ "${reg_sha}" = "${sha}" ]; then
    printf '%s\n' "${file} already exists in package registry with matching SHA-256, nothing to do"
    return 0
  fi
  if [ -n "${reg_sha}" ]; then
    fail "SHA-256 mismatch for ${file}: registry=${reg_sha}, expected=${sha}"
  fi

  work_dir=$(mktemp -d)
  # shellcheck disable=SC2064  # expand now: work_dir changes per call
  trap "rm -rf '${work_dir}'" EXIT

  printf '%s\n' "Downloading ${file} from the official GLPI Agent release"
  if ! curl -fsSL \
      "https://github.com/glpi-project/glpi-agent/releases/download/${ver}/${file}" \
      -o "${work_dir}/${file}"
  then
    fail "failed to download ${file} from glpi-project/glpi-agent release ${ver}"
  fi
  echo "${sha}  ${work_dir}/${file}" | sha256sum -c -

  printf '%s\n' "Uploading ${file} to the package registry"
  if ! curl -fsS --header "JOB-TOKEN: ${CI_JOB_TOKEN}" \
      --upload-file "${work_dir}/${file}" "${pkg_url}"
  then
    fail "failed to upload ${file} to ${pkg_url}"
  fi
  printf '%s\n' "Uploaded ${file}"
}


# The Linux AppImage is published per release next to the W-s MSI.
mirror_appimage() {
  ver=$1
  sha=$2
  file="glpi-agent-${ver}-x86_64.AppImage"
  pkg_url="${CI_API_V4_URL}/projects/${CI_PROJECT_ID}/packages/generic/glpi-agent/${ver}/${file}"

  reg_sha=$(registry_file_sha "${ver}" "${file}")
  if [ "${reg_sha}" = "${sha}" ]; then
    printf '%s\n' "${file} already exists in package registry with matching SHA-256, nothing to do"
    return 0
  fi
  if [ -n "${reg_sha}" ]; then
    fail "SHA-256 mismatch for ${file}: registry=${reg_sha}, expected=${sha}"
  fi

  work_dir=$(mktemp -d)
  # shellcheck disable=SC2064  # expand now: work_dir changes per call
  trap "rm -rf '${work_dir}'" EXIT

  printf '%s\n' "Downloading ${file} from the official GLPI Agent release"
  if ! curl -fsSL \
      "https://github.com/glpi-project/glpi-agent/releases/download/${ver}/${file}" \
      -o "${work_dir}/${file}"
  then
    fail "failed to download ${file} from glpi-project/glpi-agent release ${ver}"
  fi
  echo "${sha}  ${work_dir}/${file}" | sha256sum -c -

  printf '%s\n' "Uploading ${file} to the package registry"
  if ! curl -fsS --header "JOB-TOKEN: ${CI_JOB_TOKEN}" \
      --upload-file "${work_dir}/${file}" "${pkg_url}"
  then
    fail "failed to upload ${file} to ${pkg_url}"
  fi
  printf '%s\n' "Uploaded ${file}"
}


for var_name in \
  CI_API_V4_URL CI_PROJECT_ID CI_JOB_TOKEN \
  GLPI_AGENT_WINDOWS_X64_VERSION GLPI_AGENT_WINDOWS_X64_SHA256 \
  GLPI_AGENT_WINDOWS_X86_VERSION GLPI_AGENT_WINDOWS_X86_SHA256 \
  GLPI_AGENT_GNU_LINUX_VERSION GLPI_AGENT_GNU_LINUX_SHA256
do
  # ':-' keeps set -u from aborting before the friendly diagnostics
  eval "value=\"\${${var_name}:-}\""
  [ -n "${value}" ] || fail "required environment variable ${var_name} is not set (unset or empty)"
done

mirror_agent "${GLPI_AGENT_WINDOWS_X64_VERSION}" x64 "${GLPI_AGENT_WINDOWS_X64_SHA256}"
mirror_agent "${GLPI_AGENT_WINDOWS_X86_VERSION}" x86 "${GLPI_AGENT_WINDOWS_X86_SHA256}"
mirror_appimage "${GLPI_AGENT_GNU_LINUX_VERSION}" "${GLPI_AGENT_GNU_LINUX_SHA256}"
