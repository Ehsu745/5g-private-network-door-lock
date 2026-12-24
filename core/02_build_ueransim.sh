#!/usr/bin/env bash
# 編譯 UERANSIM（gNB 與 UE 模擬器）。核網主機與 Pi 都要各跑一次；Pi 4 上約 20～40 分鐘。
# 用法：bash core/02_build_ueransim.sh [安裝目錄，預設 ~/UERANSIM]
set -euo pipefail
dest="${1:-$HOME/UERANSIM}"

sudo apt update
sudo apt install -y git make gcc g++ cmake libsctp-dev lksctp-tools iproute2

# 固定版本：gNB 和 UE 的模擬無線訊息（RLS）跨版本不相容（12/22 Pi 5 裝到 v3.4.0、VM 是 v3.3.0，UE 一直找不到基地台）
rev="${UERANSIM_REV:-4f45e18f80b0684f7d6e29f1fea0f579e9243d68}"
[ -d "$dest/.git" ] || git clone --depth 1 https://github.com/aligungr/UERANSIM.git "$dest"
git -C "$dest" fetch -q --depth 1 origin "$rev" && git -C "$dest" checkout -q "$rev"
# 每個編譯行程約吃 1 GB，Pi 4 2GB / 4GB 開滿核心會 OOM，依記憶體限制平行數
mem_gb=$(awk '/MemTotal/ {print int($2 / 1048576)}' /proc/meminfo)
jobs=$(( mem_gb < 1 ? 1 : mem_gb ))
[ "$jobs" -gt "$(nproc)" ] && jobs=$(nproc)
make -C "$dest" -j"$jobs"

# Debian 13 / Pi OS Trixie 把 rt_tables 搬到 /usr/share/iproute2，nr-ue 只認 /etc/iproute2/rt_tables，
# 找不到就建不出 uesimtun0（"TUN configuration failure"）
if [ ! -f /etc/iproute2/rt_tables ] && [ -f /usr/share/iproute2/rt_tables ]; then
  sudo mkdir -p /etc/iproute2
  sudo cp /usr/share/iproute2/rt_tables /etc/iproute2/rt_tables
fi

ls -l "$dest"/build/nr-gnb "$dest"/build/nr-ue "$dest"/build/nr-cli
echo "完成。下一步：bash core/03_make_configs.sh <核網主機的區網 IP>"
