#!/usr/bin/env bash
# Pi 上的門鎖程式：掛掉就 3 秒後重開（熱點閃斷時 door_client 會 recv timeout 結束，5G 由 ue_watchdog 重連）。
# 影像切片位址每次 5G 重連都會變，每圈重抓。停止：pkill -f "[d]oor_loop.sh|[d]oorlink.door_client"
# 用法：setsid -f bash core/door_loop.sh --source rpicam --width 640 --count 0 [--relay /dev/ttyUSB0 ...] > ~/door.log 2>&1
export SMARTLOCK_HOME="${SMARTLOCK_HOME:-$HOME/door_pi_gesture}"
cd "$(dirname "$0")/.."
while :; do
  CC=$(ip -4 -o addr | awk 'index($4, "10.46.") == 1 { sub("/.*", "", $4); print $4; exit }')
  if [ -n "$CC" ]; then
    "$SMARTLOCK_HOME/.venv/bin/python" -m doorlink.door_client --mode edge --host 10.45.0.1 --source-ip 10.45.0.200 \
      --cctv-host 10.46.0.1 --cctv-source-ip "$CC" "$@"
    echo "$(date '+%F %T') 門鎖程式結束（代碼 $?），3 秒後重開"
  fi
  sleep 3
done
