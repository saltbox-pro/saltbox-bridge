# syntax=docker/dockerfile:1
# check=skip=SecretsUsedInArgOrEnv

# Copyright 2025 Anton Karmanov

# Licensed under the Apache License, Version 2.0.
# See LICENSE.txt file in the project root for license information.

# This file is a part of Salt.Box system.

ARG BASE_IMG='registry.altlinux.org/alt/alt:p11'

# hadolint global ignore=DL3006,DL3064,DL3015,DL3008
FROM "$BASE_IMG" AS salt-base

RUN \
  --mount=type=cache,target=/var/cache/apt,sharing=locked,id=apt \
  --mount=type=cache,target=/var/lib/apt/lists,sharing=locked,id=apt-lists \
<<EOF
set -e
mkdir --parents /var/cache/apt/archives/partial/ /var/lib/apt/lists/partial/
apt-get update
apt-get install --yes curl glibc-pthread lsb-release openssl procps
EOF

ARG SALT_VERSION='3008.5'
ARG SALT_TARBALL_SHA512='23430d299cb1a04341b2402ff13b98f6fa83077872cc736d108f0837f2d1964a87ea1b7bae3359cb5da941f1f22296697a5be482acc138069b75f44a29b13899'
ARG _SALT_TARBALL_FILENAME="salt-${SALT_VERSION}-onedir-linux-x86_64.tar.xz"
ARG _SALT_BASE_ONEDIR_URL="https://packages.broadcom.com/artifactory/saltproject-generic/onedir"
ARG _SALT_ONEDIR_URL="${_SALT_BASE_ONEDIR_URL}/${SALT_VERSION}/${_SALT_TARBALL_FILENAME}"
ARG SALT_PATH_PREFIX='/opt'

ENV SALT_PYTHON="${SALT_PATH_PREFIX}/salt/bin/python3"
ENV SALT_EXTRAS_DIR="${SALT_PATH_PREFIX}/salt/extras"
WORKDIR /root/

RUN \
  --mount=type=cache,target=/root/cache/,sharing=locked,id=salt-tarball \
<<EOF
set -eo pipefail
cd /root/cache
if [ ! -f "$_SALT_TARBALL_FILENAME" ];
  then curl -LOf "$_SALT_ONEDIR_URL";
else
  2>&1 echo "Using cached ${_SALT_TARBALL_FILENAME}"
fi
echo "${SALT_TARBALL_SHA512} ${_SALT_TARBALL_FILENAME}" | sha512sum --check
tar -xavf "${_SALT_TARBALL_FILENAME}" --directory="${SALT_PATH_PREFIX}/"
find "${SALT_PATH_PREFIX}/salt/" -maxdepth 1 -type f -executable -exec ln -s {} /usr/local/bin/ \;
ln -s "${SALT_PATH_PREFIX}/salt/bin/python3" /usr/local/bin/
EOF


FROM salt-base AS salt-master-base
RUN \
  --mount=type=cache,target=/var/cache/apt,sharing=locked,id=apt \
  --mount=type=cache,target=/var/lib/apt/lists,sharing=locked,id=apt-lists \
<<EOF
set -e
mkdir --parents /var/cache/apt/archives/partial/ /var/lib/apt/lists/partial/
apt-get update
apt-get install --yes \
  git \
  glibc-utils \
  gnupg \
  openssh-clients \
  rsync \
;
EOF

#NOTE: To avoid error messag on cleanup keys
RUN mkdir --parents /var/cache/salt/master/ /var/lib/saltbox-bridge/

COPY --chmod=755 master/entrypoint.sh /usr/local/bin/
COPY --chmod=755 master/jinja_render.py /usr/local/bin/
COPY --chmod=644 master/config/saltbox_master_id.conf /etc/salt/master.d/
COPY --chmod=u=rwX,go=rX master/templates/ /root/templates/
COPY --chmod=u=rwX,go=rX master/salt_master_local/ /srv/salt_master_local/

# GLPI Agent versions/hashes and winrepo package definition:
# formula/vars.yaml + master/salt_local/win/repo-ng/glpi_agent.sls.j2,
# delivery and rendering: formula/glpi_agent_dist.sls, formula/salt_local.sls.
# The Salt fileserver cache keeps the downloaded distributions (MSI, AppImage)
# across builds: file.managed reuses a cached source when its checksum matches
# source_hash, so no network requests happen on warm cache.
RUN \
  --mount=type=bind,source=master/salt_local,target=/opt/glpi-dist-src/master/salt_local,readonly \
  --mount=type=bind,source=formula,target=/opt/glpi-dist-src/formula,readonly \
  --mount=type=cache,target=/var/cache/salt,sharing=locked,id=glpi-dist \
<<EOF
set -euo pipefail
salt-call --local --retcode-passthrough \
  --file-root /opt/glpi-dist-src \
  state.sls formula.salt_local,formula.glpi_agent_dist
rm -rf /etc/salt/pki /etc/salt/minion_id
EOF
COPY --chmod=u=rwX,go=rX engines /srv/salt_extmod/engines/
COPY --chmod=u=rwX,go=rX runners /srv/salt_extmod/runners/
COPY --chmod=u=rwX,go=rX pillar /srv/salt_extmod/pillar/

ENV SALT_MASTER_ID='salt-master'
ENV REDIS_USERNAME=redis
ENV REDIS_PASSWORD_FILE=
ENV SALT_MASTER_LOG_LEVEL=warning
ENV SALT_MINION_LOG_LEVEL=warning

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["/usr/local/bin/salt-master"]
EXPOSE 4505 4506


FROM salt-master-base AS uv
RUN \
  --mount=type=cache,target=/var/cache/apt,sharing=locked,id=apt \
  --mount=type=cache,target=/var/lib/apt/lists,sharing=locked,id=apt-lists \
<<EOF
set -euo pipefail
mkdir --parents /var/cache/apt/archives/partial/ /var/lib/apt/lists/partial/
apt-get update

apt-get install --yes uv
EOF


FROM uv AS extras
COPY . /srv/saltbox-bridge/
ARG UV_CACHE_DIR=/root/.cache/uv/
RUN --mount=type=cache,target="$UV_CACHE_DIR",id=uv \
  uv pip install \
    --directory /srv/saltbox-bridge/ \
    --python="$SALT_PYTHON" \
    --target="$SALT_EXTRAS_DIR" \
    --no-sources \
    . \
  ;


FROM salt-master-base AS salt-master
COPY --from=extras "$SALT_EXTRAS_DIR" "$SALT_EXTRAS_DIR"


FROM uv AS salt-master-dev
ENV SALTBOX_BRIDGE_SRC_PATH=/mnt/saltbox-bridge/
COPY ./ "$SALTBOX_BRIDGE_SRC_PATH"

ENV SALTBOX_DEV_MODE=1
VOLUME /mnt/saltbox-bridge-messages/
ENV SALTBOX_BRIDGE_MESSAGES_SRC_PATH=/mnt/saltbox-bridge-messages/
RUN git config --global --add safe.directory '/mnt/*'


FROM salt-base AS salt-mock-minion
LABEL name='saltbox-salt-minion'

RUN \
  --mount=type=cache,target=/var/cache/apt,sharing=locked,id=apt \
  --mount=type=cache,target=/var/lib/apt/lists,sharing=locked,id=apt-lists \
<<EOF
set -euo pipefail
mkdir --parents /var/cache/apt/archives/partial/ /var/lib/apt/lists/partial/
apt-get update
apt-get install --yes \
  fusioninventory-agent \
  less \
;
EOF

RUN mkdir --parents /etc/salt/minion.d/
COPY --chmod=755 minion/minion_entrypoint.sh /usr/local/bin/

ENV SALT_MASTER=salt-master
ENV MINION_ID_PREFIX=mock-minion
ENV SALT_MOCK_MINION_LOG_LEVEL=warning
#NOTE: How often to rentry on master hostname lookup error (sec)
ENV SALT_MOCK_MINION_RETRY_DNS=30

ENTRYPOINT ["/usr/local/bin/minion_entrypoint.sh"]
CMD ["salt-minion"]
