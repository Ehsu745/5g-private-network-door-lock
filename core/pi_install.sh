#!/usr/bin/env bash
# 借來的 Pi 當門鎖：裝 UERANSIM（沿用 02_build_ueransim.sh），並記下裝了什麼，給 pi_uninstall.sh 全部清掉。
# 用法（在 Pi 上）：bash ~/5g-door-access/core/pi_install.sh      會問一次 sudo 密碼，Pi 5 約 10 分鐘
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
state=~/.door5g-install
mkdir -p "$state" "$here/generated"
# 只在第一次記：重跑安裝不能把自己裝的東西當成「原本就有」
[ -f "$state/packages.before" ] || dpkg-query -W -f '${Package}\n' | sort > "$state/packages.before"
[ -f "$state/rt_tables.existed" ] || { [ -f /etc/iproute2/rt_tables ] && echo yes || echo no; } > "$state/rt_tables.existed"
bash "$here/02_build_ueransim.sh"
echo "安裝完成。移除：bash ~/5g-door-access/core/pi_uninstall.sh"
