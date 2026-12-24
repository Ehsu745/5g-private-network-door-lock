#!/usr/bin/env bash
# -Local 模式（VM 裡執行，start.ps1 會呼叫）：沒有 Pi 4 時，用 VM 裡的命名空間 UE 當門鎖，
# 鏡頭畫面從 Windows 的 win/cam_server.py 拿。門禁和影像仍走 5G 兩個切片，和 Pi 4 同一個 SUPI。
# 用法：bash win/local_door.sh <Windows 的 IP>   （起 UE + door_client）
#       bash win/local_door.sh stop            （停掉，模擬門鎖斷電）
set -euo pipefail
cd "$(dirname "$0")/.."
ns=ue5g

sudo pkill -f '[d]oorlink.door_client' || true
sudo pkill -x nr-ue || true
[ "${1:-}" = stop ] && { echo "已停止模擬門鎖"; exit; }
win="${1:?要給 Windows 的 IP}"
sleep 1

# 命名空間裡的 door_client 要連到 Windows 拿畫面：經 VM 轉送並換成 VM 的位址
sudo sysctl -qw net.ipv4.ip_forward=1
sudo iptables -t nat -C POSTROUTING -s 10.200.0.0/30 -j MASQUERADE 2>/dev/null ||
  sudo iptables -t nat -A POSTROUTING -s 10.200.0.0/30 -j MASQUERADE

setsid nohup bash core/run_ue_netns.sh > ~/ue.log 2>&1 < /dev/null &
for _ in $(seq 20); do
  addrs=$(sudo ip netns exec $ns ip -4 -o addr 2>/dev/null || true)
  ue=$(awk 'index($4, "10.45.") == 1 { sub("/.*", "", $4); print $4; exit }' <<< "$addrs")
  cc=$(awk 'index($4, "10.46.") == 1 { sub("/.*", "", $4); print $4; exit }' <<< "$addrs")
  [ -n "$ue" ] && [ -n "$cc" ] && break
  sleep 1
done
[ -n "$ue" ] && [ -n "$cc" ] || { tail -5 ~/ue.log; echo "UE 沒建好兩個 PDU session，看 ~/ue.log" >&2; exit 1; }
echo "[ OK ] 模擬門鎖：門禁 $ue、影像 $cc"

got=
for _ in 1 2 3; do curl -sf -o /dev/null --max-time 5 "http://$win:8554/" && { got=1; break; }; sleep 1; done
[ -n "$got" ] ||
  { echo "VM 拿不到 Windows 的鏡頭畫面（http://$win:8554/）：cam_server 沒開，或 Windows 防火牆擋住" >&2; exit 1; }

sudo setsid nohup ip netns exec $ns "$HOME/smartlock_home/.venv/bin/python" -u -m doorlink.door_client \
  --mode edge --host 10.45.0.1 --source-ip "$ue" --cctv-host 10.46.0.1 --cctv-source-ip "$cc" \
  --source "url:http://$win:8554/" --width 640 --count 0 --sim > ~/door.log 2>&1 < /dev/null &
sleep 6   # door_client 拿不到畫面時，urlopen 5 秒逾時才會結束
pgrep -f '[d]oorlink.door_client' > /dev/null || { tail -5 ~/door.log; echo "door_client 起不來，看 ~/door.log" >&2; exit 1; }
echo "[ OK ] door_client 在跑（紀錄：~/door.log）"
