#!/usr/bin/env bash
# 檢查這台 Linux 主機能不能跑 5G 核網。每一項都是第 1 週會卡住的地方。
# 用法：bash core/00_preflight.sh
fail=0
ok()   { printf '  [ OK ] %s\n' "$1"; }
bad()  { printf '  [FAIL] %s\n         -> %s\n' "$1" "$2"; fail=1; }

echo "== 5G 核網環境檢查 =="

[ "$(uname -s)" = "Linux" ] && ok "Linux kernel $(uname -r)" \
  || bad "不是 Linux" "Open5GS 與 UERANSIM 只能跑在 Linux，請用實體機或 VM"

# NGAP（gNB <-> AMF）走 SCTP，kernel 沒有 SCTP 就完全無法註冊。
if python3 - <<'PY' 2>/dev/null
import socket, sys
try:
    socket.socket(socket.AF_INET, socket.SOCK_STREAM, 132).close()
except OSError:
    sys.exit(1)
PY
then ok "kernel 支援 SCTP"
else bad "kernel 不支援 SCTP" "試 sudo modprobe sctp；容器或精簡 kernel 常缺這個，請改用完整的 Ubuntu VM"
fi

[ -c /dev/net/tun ] && ok "/dev/net/tun 存在" \
  || bad "沒有 /dev/net/tun" "UPF 的 ogstun 與 UE 的 uesimtun0 都需要 TUN"

if [ -r /etc/os-release ]; then
  . /etc/os-release
  case "$VERSION_CODENAME" in
    jammy|noble) ok "Ubuntu $VERSION_ID ($VERSION_CODENAME)";;
    *) bad "發行版是 ${PRETTY_NAME:-unknown}" "安裝腳本只針對 Ubuntu 22.04 / 24.04 寫";;
  esac
fi

command -v ip >/dev/null && ok "iproute2 已安裝" || bad "沒有 ip 指令" "sudo apt install iproute2"

lan_ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[ -n "$lan_ip" ] && ok "對外 IP：$lan_ip（Pi 上的 UE 要連得到這個位址）" \
  || bad "找不到對外 IP" "VM 請用橋接（bridged）網路，NAT 模式下 Pi 連不進來"

echo
[ $fail -eq 0 ] && echo "全部通過，可以執行 01_install_core.sh" || echo "有項目未通過，先處理再往下。"
exit $fail
