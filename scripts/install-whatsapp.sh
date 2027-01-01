#!/usr/bin/env bash
# Run as the human who will read the inbox. Privileged steps install only.
set -euo pipefail
cd "$(dirname "$0")/.."
if (( EUID == 0 )); then echo "Run as your normal CLI user, without sudo."; exit 1; fi
for tool in go cc setfacl qrencode sudo; do command -v "$tool" >/dev/null || { echo "Missing $tool"; exit 1; }; done
state=/var/lib/jarvis-whatsapp
dest=/usr/local/libexec/jarvis-whatsapp
reader=$(id -un)
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
(
    cd whatsapp
    export CGO_ENABLED=1
    go mod download
    go mod verify
    go test -mod=readonly ./...
    go build -buildvcs=false -mod=readonly -trimpath -o "$build/receiver" .
)
if ! id jarvis-wa >/dev/null 2>&1; then
    sudo useradd --system --user-group --home-dir "$state" --no-create-home --shell /usr/bin/nologin jarvis-wa
fi
sudo install -D -m 0755 "$build/receiver" "$dest"
sudo install -d -m 0711 -o root -g root "$state"
sudo install -d -m 0700 -o jarvis-wa -g jarvis-wa "$state/private" "$state/inbox"
# The CLI can traverse the inbox and read exactly one file. No access to device keys.
sudo -u jarvis-wa touch "$state/inbox/messages.db"
sudo -u jarvis-wa chmod 0600 "$state/inbox/messages.db"
sudo -u jarvis-wa setfacl -m "u:$reader:--x" "$state/inbox"
sudo -u jarvis-wa setfacl -m "u:$reader:r--" "$state/inbox/messages.db"
sudo install -m 0644 systemd/jarvis-whatsapp.service /etc/systemd/system/
sudo systemctl daemon-reload
echo "Installed for $reader. Pair separately, then enable the system service."
