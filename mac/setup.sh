#!/usr/bin/env bash
# 第一次安裝（另一台 Mac）：建 Ubuntu VM，裝 Open5GS + UERANSIM + Kamailio + 邊緣辨識，設定 ssh。只跑一次，約 30～40 分鐘。
# 人臉資料用 mac/pack.sh 在原本那台 Mac 打包的 smartlock_home.tgz。
# 用法（Mac 先連上 demo 要用的熱點）：
#   multipass networks                                   # 找 Wi-Fi 那張卡，通常是 en0
#   bash mac/setup.sh en0 ~/Downloads/5g-door-mac/smartlock_home.tgz
set -euo pipefail
NET="${1:?用法：bash mac/setup.sh <網卡，例如 en0> <smartlock_home.tgz>}"
BUNDLE="${2:?用法：bash mac/setup.sh <網卡> <smartlock_home.tgz>}"
NAME="${VM_NAME:-core5g}"
repo="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$BUNDLE" ] || { echo "找不到 $BUNDLE" >&2; exit 1; }
command -v multipass >/dev/null || { echo "沒有 multipass，先安裝：brew install --cask multipass" >&2; exit 1; }
VM() { multipass exec "$NAME" -- bash -lc "$1"; }

echo "== 1/7 建 VM =="
if multipass list --format csv | grep -q "^$NAME,"; then
  echo "VM $NAME 已存在，略過建立"; multipass start "$NAME"
else
  multipass launch 24.04 --name "$NAME" --cpus 4 --memory 4G --disk 20G --network "$NET"
fi

echo "== 2/7 讓這台 Mac 能直接 ssh 進 VM（demo.sh 用 ssh，換網路後 multipass exec 常連不上）=="
[ -f ~/.ssh/id_ed25519.pub ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
VM "grep -qF '$(cat ~/.ssh/id_ed25519.pub)' ~/.ssh/authorized_keys || echo '$(cat ~/.ssh/id_ed25519.pub)' >> ~/.ssh/authorized_keys"

echo "== 3/7 傳專案進 VM =="
tar -czf /tmp/door-repo.tgz --exclude=runs --exclude=generated --exclude=__pycache__ --exclude=.venv -C "$repo" .
multipass transfer /tmp/door-repo.tgz "$NAME:/home/ubuntu/door-repo.tgz" && rm /tmp/door-repo.tgz
VM 'mkdir -p ~/5g-door-access && tar -xzf ~/door-repo.tgz -C ~/5g-door-access && rm ~/door-repo.tgz'

echo "== 4/7 檢查環境、安裝 Open5GS 與 MongoDB =="
VM 'cd ~/5g-door-access && bash core/00_preflight.sh && bash core/01_install_core.sh'

echo "== 5/7 編譯 UERANSIM（約 10 分鐘）=="
VM 'cd ~/5g-door-access && bash core/02_build_ueransim.sh'

echo "== 6/7 產生設定、註冊訂戶、SIP 帳號 =="
ip=$(VM "ip -4 -o addr show dev eth1 | awk '{print \$4}' | cut -d/ -f1")
[ -n "$ip" ] || { echo "eth1 沒有 IP：橋接沒成功，確認 Mac 連著熱點、網卡名稱對不對" >&2; exit 1; }
echo "VM 橋接位址 eth1 = $ip"
VM "cd ~/5g-door-access && bash core/06_slices.sh && bash core/03_make_configs.sh $ip && bash core/04_add_subscriber.sh && bash core/07_sip.sh"

echo "== 7/7 邊緣辨識環境（人臉資料 + Python venv）=="
multipass transfer "$BUNDLE" "$NAME:/home/ubuntu/smartlock_home.tgz"
VM 'mkdir -p ~/smartlock_home && tar -xzf ~/smartlock_home.tgz -C ~/smartlock_home && rm ~/smartlock_home.tgz && chmod 700 ~/smartlock_home'
VM 'sudo apt-get install -y -q python3-venv >/dev/null && python3 -m venv ~/smartlock_home/.venv && ~/smartlock_home/.venv/bin/pip install -q opencv-python-headless==4.11.0.86 numpy pymongo'
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m unittest discover -s tests 2>&1 | tail -3'
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m doorlink.doordb init --smartlock ~/smartlock_home'
# 打包時匯出的住戶（含後來用 doorlink.enroll 新增的）蓋回去
VM '[ -f ~/smartlock_home/door_residents.json ] && mongoimport --quiet --db door --collection residents --drop --jsonArray --file ~/smartlock_home/door_residents.json && echo "已匯入住戶：$(mongosh door --quiet --eval "db.residents.find().toArray().map(r=>r.name).join(\", \")")" || true'
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m doorlink.doordb add-lock --supi imsi-999700000000001 --ip 10.45.0.200 --location 前門'

echo
echo "== Pi 的 ssh =="
[ -f "$(dirname "$0")/../.env" ] || { cp "$(dirname "$0")/../.env.example" "$(dirname "$0")/../.env"; echo "已建立 .env：把 PI= 改成門鎖 Pi 的 帳號@主機"; }
echo "Pi 開機、連同一個熱點後，跑一次（會問 Pi 的密碼）：ssh-copy-id <PI 的 帳號@主機>"
echo
echo "安裝完成。VM 位址 $ip。新的 Linphone 密碼（每台 VM 不同）：$(VM 'sed -n s/^OWNER_PASS=//p ~/door_sip.env')"
echo "展示當天：bash mac/demo.sh"
