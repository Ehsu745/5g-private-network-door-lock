#!/usr/bin/env bash
# 在門鎖端（Pi 或筆電）啟動模擬 UE。需要 root 才能建立 uesimtun0。
# 成功時會看到 "PDU Session establishment is successful" 與 TUN 介面的 IP。
here="$(cd "$(dirname "$0")" && pwd)"
exec sudo "${UERANSIM:-$HOME/UERANSIM}/build/nr-ue" -c "${1:-$here/generated/ue.yaml}"
