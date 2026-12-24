#!/usr/bin/env bash
# 在門鎖端執行：確認流量真的經過 PDU session，而不是走一般區網。
# 用法：bash core/05_verify.sh [邊緣伺服器位址，預設 10.45.0.1]
target="${1:-10.45.0.1}"
# 雙切片時 uesimtun0/1 誰是門禁不固定（看哪個 PDU session 先建好），改用網段找：門禁 10.45、影像 10.46
addr_in() { ip -4 -o addr | awk -v p="$1" 'index($4, p) == 1 { print $2, substr($4, 1, index($4, "/") - 1); exit }'; }
read -r dev ue_ip <<< "$(addr_in 10.45.)"
[ -n "$ue_ip" ] || { echo "[FAIL] 沒有門禁切片（10.45.x）的位址，UE 尚未建立 PDU session"; exit 1; }
echo "[ OK ] 切片 A 門禁 $dev = $ue_ip"
read -r cdev cctv_ip <<< "$(addr_in 10.46.)"
if [ -n "$cctv_ip" ]; then echo "[ OK ] 切片 B 影像 $cdev = $cctv_ip"; else echo "[WARN] 沒有影像切片（10.46.x）的位址"; fi

if ping -I "$ue_ip" -c 3 -W 2 "$target" >/dev/null; then
  echo "[ OK ] 經由 $dev ping 得到 $target"
else
  echo "[FAIL] 經由 $dev ping 不到 $target"
  echo "       -> 核網主機上檢查：ip addr show ogstun；sysctl net.ipv4.ip_forward"
  exit 1
fi
echo
echo "最後一步請在『核網主機』另開終端機確認封包有 GTP-U 封裝（gNB 與 UPF 之間走 loopback）："
echo "  sudo tcpdump -i lo -n udp port 2152 -c 5"
echo "門鎖端送資料時那邊要有輸出；沒有的話代表流量沒進核網。"
