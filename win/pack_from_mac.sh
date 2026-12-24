#!/usr/bin/env bash
# 在 Mac 上執行：把 VM 裡邊緣端用的人臉資料（smartlock 程式、face_feats.npz、id_map.txt、模型）打包，帶去 Windows。
# 不含 .venv（Windows 上的 VM 是 amd64，要重建）與錄下的畫面。檔案裡有人臉特徵，不要放雲端或傳群組。
# 用法：bash win/pack_from_mac.sh [輸出資料夾，預設 ~/Downloads/5g-door-win]
set -euo pipefail
out="${1:-$HOME/Downloads/5g-door-win}"
mkdir -p "$out"
# 用系統的 ssh，不用 multipass exec：Mac 換網路後 multipass exec 常被 macOS 擋（No route to host）
vm="${VM_SSH:-ubuntu@192.168.252.2}"
if ssh -o ConnectTimeout=5 "$vm" true 2>/dev/null; then
  # 門禁資料庫的住戶（含 doorlink.enroll 後來新增的，face_feats.npz 裡沒有）一起帶，新機器 setup 時匯回去
  ssh "$vm" 'mongoexport --quiet --db door --collection residents --jsonArray --out /home/ubuntu/smartlock_home/door_residents.json && chmod 600 /home/ubuntu/smartlock_home/door_residents.json'
  ssh "$vm" 'tar -czf /tmp/smartlock_home.tgz -C /home/ubuntu/smartlock_home --exclude=.venv --exclude=frames640 --exclude=__pycache__ .'
  scp -q "$vm:/tmp/smartlock_home.tgz" "$out/smartlock_home.tgz"
  ssh "$vm" 'rm -f /tmp/smartlock_home.tgz'
elif [ -f "$out/smartlock_home.tgz" ]; then
  echo "VM 沒開，沿用上次的 $out/smartlock_home.tgz（人臉資料有改過就先開 VM 再打包）"
else
  echo "VM 沒開，也沒有上次的 smartlock_home.tgz：先 multipass start core5g" >&2; exit 1
fi
chmod 600 "$out/smartlock_home.tgz"
ls -l "$out/smartlock_home.tgz"


# 連同專案一起放進同一個資料夾並壓縮，整包帶去 Windows
rsync -a --delete --delete-excluded --exclude runs --exclude .venv --exclude __pycache__ --exclude generated --exclude .DS_Store --exclude '._*' --exclude _private --exclude .env \
  "$(cd "$(dirname "$0")/.." && pwd)/" "$out/5g-door-access/"
# 最外層先清掉舊的說明和 .bat（改名或刪掉的檔案才不會殘留在 zip 裡），只留人臉資料 smartlock_home.tgz
find "$out" -maxdepth 1 -type f ! -name smartlock_home.tgz -delete
cp "$out/5g-door-access/docs/setup-windows.md" "$out/操作步驟.md"; cp "$out/5g-door-access/win/一鍵移除.bat" "$out/5g-door-access/win/一鍵Demo.bat" "$out/"
cp "$out/5g-door-access/docs/setup-mac.md" "$out/Mac操作步驟.md"
# 期末發表的簡報與講稿（不含人臉資料），有的話一起帶
rep="$HOME/Downloads/期末成果發表"
if [ -d "$rep" ]; then rsync -a --delete --exclude _原始檔 --exclude .DS_Store "$rep/" "$out/期末成果發表/"; fi
rm -f "$out.zip"
# 用 Python zipfile：中文檔名會標成 UTF-8，Windows 檔案總管解壓縮才不會變亂碼（macOS 的 zip 不會標）
python3 - "$out" <<'PY'
import os, sys, zipfile
out = sys.argv[1]
with zipfile.ZipFile(out + ".zip", "w", zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk(out):
        dirs.sort()
        for f in sorted(files):
            if f != ".DS_Store" and not f.startswith("._"):
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, out))
PY
ls -l "$out" "$out.zip"
