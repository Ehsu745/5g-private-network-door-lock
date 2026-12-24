#!/usr/bin/env bash
# 打包帶去另一台 Mac：專案（不含 Windows 用的檔）＋ VM 裡的人臉資料（含門禁資料庫住戶）＋ Mac 操作步驟（docs/setup-mac.md）。
# 檔案裡有人臉特徵，不要放雲端或傳群組。用法：bash mac/pack.sh [輸出資料夾，預設 ~/Downloads/5g-door-mac]
set -euo pipefail
out="${1:-$HOME/Downloads/5g-door-mac}"
repo="$(cd "$(dirname "$0")/.." && pwd)"
vm="${VM_SSH:-ubuntu@192.168.252.2}"
mkdir -p "$out"
if ssh -o ConnectTimeout=5 "$vm" true 2>/dev/null; then
  # 門禁資料庫的住戶（含 doorlink.enroll 新增的，face_feats.npz 裡沒有），mac/setup.sh 會匯回去
  ssh "$vm" 'mongoexport --quiet --db door --collection residents --jsonArray --out ~/smartlock_home/door_residents.json && chmod 600 ~/smartlock_home/door_residents.json'
  ssh "$vm" 'tar -czf /tmp/smartlock_home.tgz -C ~/smartlock_home --exclude=.venv --exclude=frames640 --exclude=__pycache__ .'
  scp -q "$vm:/tmp/smartlock_home.tgz" "$out/smartlock_home.tgz"; ssh "$vm" 'rm -f /tmp/smartlock_home.tgz'
elif [ ! -f "$out/smartlock_home.tgz" ]; then
  echo "VM 沒開：先 multipass start core5g" >&2; exit 1
else
  echo "VM 沒開，沿用上次的 $out/smartlock_home.tgz（人臉資料有改過就先開 VM 再打包）"
fi
chmod 600 "$out/smartlock_home.tgz"
# Windows 專用的不帶；win/cam_server.py（Pi 上登錄人臉、預覽用）留著
rsync -a --delete --delete-excluded --exclude runs --exclude .venv --exclude __pycache__ --exclude generated --exclude .DS_Store --exclude '._*' \
  --exclude _private --exclude docs/setup-windows.md --exclude 'win/*.ps1' --exclude 'win/*.bat' --exclude win/demo_vm.sh --exclude win/local_door.sh \
  --exclude win/pack_from_mac.sh "$repo/" "$out/5g-door-access/"
find "$out" -maxdepth 1 -type f ! -name smartlock_home.tgz -delete
cp "$repo/docs/setup-mac.md" "$out/操作步驟.md"
rep="$HOME/Downloads/期末成果發表"
[ -d "$rep" ] && rsync -a --delete --exclude _原始檔 --exclude .DS_Store "$rep/" "$out/期末成果發表/"
rm -f "$out.zip"
( cd "$(dirname "$out")" && ditto -c -k --keepParent --norsrc "$(basename "$out")" "$out.zip" )
ls -l "$out" "$out.zip"
