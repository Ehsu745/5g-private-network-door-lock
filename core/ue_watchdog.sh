#!/usr/bin/env bash
# 在門鎖端跑：每 5 秒經兩條切片各 ping 一次核網（10.45.0.1、10.46.0.1），任一條連續 3 次失敗就重啟 nr-ue。
# 熱點斷線後 gNB 會釋放 UE，介面卻殘留；radio link failure 後 UERANSIM 的 Service Request 常只恢復門禁切片、影像切片不通。
# 用法：sudo bash core/ue_watchdog.sh [邊緣位址，預設 10.45.0.1]   （取代手動起 UE；Ctrl+C 結束會一併關掉 UE）
[ "$(id -u)" = 0 ] || { echo "要用 sudo 跑"; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
target="${1:-10.45.0.1}"
nrue="${UERANSIM:-$(eval echo ~"${SUDO_USER:-root}")/UERANSIM}/build/nr-ue"
log="${UE_LOG:-/tmp/ue.log}"

start_ue() {
  pkill -x nr-ue; sleep 5   # 等 gNB 判定舊 UE signal lost、放掉舊 context；太快重連，AMF 清舊 context 時會連新的一起釋放（12/22 首次重連必失敗）
  iw dev wlan0 set power_save off 2>/dev/null   # Pi Wi-Fi 省電會掉封包、延遲尖峰；只改執行中狀態，不動存好的 Wi-Fi 設定，換熱點後每次重啟都會再關
  setsid "$nrue" -c "$here/generated/ue.yaml" >> "$log" 2>&1 < /dev/null &
  echo "$(date '+%F %T') 啟動 nr-ue（log：$log）"
  sleep 10   # 等註冊與 PDU session
}
trap 'pkill -x nr-ue; exit' INT TERM

start_ue
fails=0
while true; do
  ue_ip=$(ip -4 -o addr | awk 'index($4, "10.45.") == 1 { sub("/.*", "", $4); print $4; exit }')   # 門禁切片
  cc_ip=$(ip -4 -o addr | awk 'index($4, "10.46.") == 1 { sub("/.*", "", $4); print $4; exit }')   # 影像切片
  if [ -n "$ue_ip" ] && ping -I "$ue_ip" -c 1 -W 2 "$target" >/dev/null 2>&1 \
     && [ -n "$cc_ip" ] && ping -I "$cc_ip" -c 1 -W 2 10.46.0.1 >/dev/null 2>&1; then
    fails=0
  else
    fails=$((fails + 1))
    echo "$(date '+%F %T') 切片 ping 失敗（$fails/3）"
    [ "$fails" -ge 3 ] && { start_ue; fails=0; }
  fi
  sleep 5
done
