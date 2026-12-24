#!/usr/bin/env bash
# 在核網主機上單機測 UE：把 nr-ue 放進獨立的網路命名空間，模擬「另一台機器」。
#
# 為什麼需要：UE 和 UPF 在同一個 kernel 時，UE 位址 10.45.0.x 是本機位址，
# 從 ogstun 進來的封包「來源是自己」會被當成 martian 丟掉；回程也會直接本機遞交、不經 GTP。
# 放進命名空間後，UE 只能經 veth → gNB → GTP-U → UPF 出去，路徑和 Pi 上一樣。
#
# 用法：bash core/run_ue_netns.sh [ue.yaml]   （前景執行，Ctrl-C 結束）
#       在命名空間裡跑其他指令：sudo ip netns exec ue5g <指令>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ns=ue5g
host_if=veth-ue5g
ns_if=veth0
host_addr=10.200.0.1
ns_addr=10.200.0.2

if ! sudo ip netns list | grep -qw "$ns"; then
  sudo ip netns add "$ns"
  sudo ip link add "$host_if" type veth peer name "$ns_if" netns "$ns"
  sudo ip addr add "$host_addr/30" dev "$host_if"
  sudo ip link set "$host_if" up
  sudo ip netns exec "$ns" ip addr add "$ns_addr/30" dev "$ns_if"
  sudo ip netns exec "$ns" ip link set "$ns_if" up
  sudo ip netns exec "$ns" ip link set lo up
  # 只為了連到 gNB 的 linkIp（本機區網 IP）；PDU session 的路由由 nr-ue 自己加在 uesimtun0 上
  sudo ip netns exec "$ns" ip route add default via "$host_addr"
  echo "已建立命名空間 $ns（$ns_addr ↔ $host_addr）"
fi

exec sudo ip netns exec "$ns" "${UERANSIM:-$HOME/UERANSIM}/build/nr-ue" -c "${1:-$here/generated/ue.yaml}"
