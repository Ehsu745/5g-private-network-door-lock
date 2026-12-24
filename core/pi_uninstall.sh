#!/usr/bin/env bash
# 一鍵移除 pi_install.sh 裝的東西：停掉門鎖相關程式，刪 UERANSIM、門禁程式、log，
# 移除安裝時新增的 apt 套件和 rt_tables。原本就有的套件、~/door_pi_gesture 都不動。
# 用法（在 Pi 上）：bash ~/5g-door-access/core/pi_uninstall.sh      會問 sudo 密碼
set -uo pipefail
state=~/.door5g-install
[ -d "$state" ] || { echo "找不到安裝紀錄（$state），只清程式和檔案"; }
sudo -v || exit 1
echo "1. 停掉門鎖程式、看門狗、5G 模組"
sudo pkill -f "[u]e_watchdog"; sudo pkill -x nr-ue; pkill -f "[d]oorlink.door_client"; pkill -f "[c]am_server.py"; sleep 1
if [ -f "$state/packages.before" ]; then
  added=$(comm -13 "$state/packages.before" <(dpkg-query -W -f '${Package}\n' | sort))
  if [ -n "$added" ]; then
    echo "2. 移除安裝時新增的套件：$(echo $added)"
    # shellcheck disable=SC2086
    sudo apt-get purge -y $added
  else
    echo "2. 沒有新增的套件"
  fi
fi
if [ "$(cat "$state/rt_tables.existed" 2>/dev/null)" = no ]; then
  echo "3. 移除安裝時建立的 /etc/iproute2/rt_tables"
  sudo rm -f /etc/iproute2/rt_tables
  sudo rmdir /etc/iproute2 2>/dev/null
fi
echo "4. 刪除 UERANSIM、門禁程式、log"
rm -rf ~/UERANSIM ~/5g-door-access ~/door.log ~/watchdog.log
sudo rm -f /tmp/ue.log /tmp/calib_now -r
rm -rf "$state"
echo "移除完成。"
