#!/usr/bin/env bash
# 在核網主機上啟動模擬 gNB。成功時會看到 "NG Setup procedure is successful"。
here="$(cd "$(dirname "$0")" && pwd)"
exec "${UERANSIM:-$HOME/UERANSIM}/build/nr-gnb" -c "$here/generated/gnb.yaml"
