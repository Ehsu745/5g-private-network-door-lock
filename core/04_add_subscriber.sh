#!/usr/bin/env bash
# 把 UE 的訂戶資料寫進核網。值直接讀自 generated/ue.yaml，避免兩邊抄錯（註冊失敗最常見的原因）。
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ue="$here/generated/ue.yaml"
[ -f "$ue" ] || { echo "先執行 03_make_configs.sh" >&2; exit 1; }

val() { sed -n -E "s/^$1:[[:space:]]*'?([^'#[:space:]]+)'?.*/\1/p" "$ue" | head -1; }
imsi="$(val supi)"; imsi="${imsi#imsi-}"
key="$(val key)"; opc="$(val op)"
[ "$(val opType)" = "OPC" ] || { echo "ue.yaml 的 opType 不是 OPC，open5gs-dbctl 只收 OPc" >&2; exit 1; }

dbctl="$(command -v open5gs-dbctl || true)"
if [ -z "$dbctl" ]; then
  dbctl="$here/generated/open5gs-dbctl"
  curl -fsSL https://raw.githubusercontent.com/open5gs/open5gs/main/misc/db/open5gs-dbctl -o "$dbctl"
  chmod +x "$dbctl"
fi

"$dbctl" remove "$imsi" >/dev/null 2>&1 || true
# 兩個切片，S-NSSAI 和 DNN 要與 03_make_configs.sh、06_slices.sh 一致
"$dbctl" add_ue_with_slice "$imsi" "$key" "$opc" door 1 000001
"$dbctl" update_slice "$imsi" cctv 1 000002
# 門鎖在門禁切片用固定 IP，邊緣端才能把來源 IP 對回 SUPI（slice.0.session.0 = door）
# shortcut: 固定 IP 也在 SMF 的動態位址池裡，UE 多到 200 台以上才可能撞到；要上線就把池子切開
lock_ip="${LOCK_IP:-10.45.0.200}"
"$dbctl" static_ip "$imsi" "$lock_ip" >/dev/null
echo "門鎖 imsi-$imsi 在門禁切片的固定 IP：$lock_ip"
echo "門禁資料庫也要登記：python -m doorlink.doordb add-lock --supi imsi-$imsi --ip $lock_ip --location 前門"
echo "已註冊訂戶 IMSI $imsi（切片 A：sst 1 sd 000001 DNN door；切片 B：sst 1 sd 000002 DNN cctv）"
"$dbctl" showfiltered
