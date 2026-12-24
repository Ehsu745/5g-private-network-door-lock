#!/usr/bin/env bash
# 安裝 MongoDB 與 Open5GS（依官方 Quickstart 的 Ubuntu 步驟）。
# Open5GS 預設設定即可使用：PLMN 999/70、AMF 127.0.0.5、UPF 127.0.0.7、UE 網段 10.45.0.0/16。
set -euo pipefail
. /etc/os-release

sudo apt update
sudo apt install -y gnupg curl software-properties-common

if ! command -v mongod >/dev/null; then
  curl -fsSL https://pgp.mongodb.com/server-8.0.asc \
    | sudo gpg -o /usr/share/keyrings/mongodb-server-8.0.gpg --dearmor
  echo "deb [ arch=amd64,arm64 signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] https://repo.mongodb.org/apt/ubuntu ${VERSION_CODENAME}/mongodb-org/8.0 multiverse" \
    | sudo tee /etc/apt/sources.list.d/mongodb-org-8.0.list
  sudo apt update
  sudo apt install -y mongodb-org
fi
sudo systemctl enable --now mongod

sudo add-apt-repository -y ppa:open5gs/latest
sudo apt update
sudo apt install -y open5gs

echo
echo "== 服務狀態 =="
systemctl --no-pager --type=service --state=running | grep -E 'open5gs|mongod' || true
echo
echo "AMF 與 UPF 必須在上面的清單裡。缺的話：journalctl -u open5gs-amfd -n 50"
