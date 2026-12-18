#!/usr/bin/env bash

# Airony Host Preparation V0.1
# Pro scientia et humanitate!

set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: Run with root privileges"
    exit 1
fi

printf '\n=== PLATFORM PREFLIGHT ===\n'

. /etc/os-release

if [[ "$ID" != "ubuntu" ||
      "$VERSION_ID" != "26.04" ||
      "$(dpkg --print-architecture)" != "amd64" ]]; then
    echo "ERROR: Unsupported reference platform"
    exit 1
fi

printf 'OS: %s\n' "$PRETTY_NAME"
printf 'Architecture: %s\n' "$(dpkg --print-architecture)"
printf 'Platform preflight: PASS\n'

printf '\n=== BASE DEPENDENCIES ===\n'

apt-get update -o APT::Update::Error-Mode=any

apt-get install -y --no-install-recommends --no-remove \
    python3 \
    ca-certificates \
    curl \
    git \
    acl \
    ufw

printf '\n=== DOCKER REPOSITORY ===\n'

install -m 0755 -d /etc/apt/keyrings

curl -fsSL \
    https://download.docker.com/linux/ubuntu/gpg \
    -o /etc/apt/keyrings/docker.asc

chmod 0644 /etc/apt/keyrings/docker.asc

cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF

apt-get update -o APT::Update::Error-Mode=any

printf '\n=== PINNED DOCKER INSTALLATION ===\n'

packages=(
    "docker-ce=5:29.10.1-1~ubuntu.26.04~resolute"
    "docker-ce-cli=5:29.10.1-1~ubuntu.26.04~resolute"
    "containerd.io=2.4.2-4~ubuntu.26.04~resolute"
    "docker-buildx-plugin=0.39.1-1~ubuntu.26.04~resolute"
    "docker-compose-plugin=5.8.1-1~ubuntu.26.04~resolute"
)

apt-get install -y --no-install-recommends --no-remove \
    "${packages[@]}"

printf '\n=== SERVICE ACTIVATION ===\n'

systemctl enable --now containerd.service docker.service

printf '\n=== PACKAGE VERSION VERIFICATION ===\n'

for entry in "${packages[@]}"; do
    package="${entry%%=*}"
    expected="${entry#*=}"
    actual=$(dpkg-query -W -f='${Version}' "$package")

    if [[ "$actual" != "$expected" ]]; then
        echo "ERROR: Version mismatch: $package"
        exit 1
    fi

    printf 'PASS: %s %s\n' "$package" "$actual"
done

printf '\n=== FUNCTIONAL VERIFICATION ===\n'

systemctl is-active containerd.service
systemctl is-active docker.service
systemctl is-enabled containerd.service
systemctl is-enabled docker.service

docker version
docker compose version
docker buildx version
docker info --format 'Docker server: {{.ServerVersion}}'

python3 --version
git --version
ufw status

printf '\nHost preparation: PASS\n'
