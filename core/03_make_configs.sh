#!/usr/bin/env bash
# 由 UERANSIM 內附的 open5gs 範例設定產生 gNB 與 UE 設定檔。
# 改的值：gNB 的 linkIp（改成區網 IP，讓 Pi 上的 UE 連得到）、UE 的 gnbSearchList，以及雙切片：
#   切片 A 門禁 sst 1 / sd 000001 / DNN door（10.45.0.0/16）
#   切片 B 影像 sst 1 / sd 000002 / DNN cctv（10.46.0.0/16）
# 兩個 session 同時建立，誰拿 uesimtun0 不固定；門鎖端一律用網段（10.45. / 10.46.）找介面。
# PLMN、金鑰沿用範例值，和 Open5GS 預設及 04_add_subscriber.sh、06_slices.sh 一致。
# 用法：bash core/03_make_configs.sh <核網主機區網 IP> [UERANSIM 目錄]
set -euo pipefail
host_ip="${1:?用法：03_make_configs.sh <核網主機區網 IP> [UERANSIM 目錄]}"
ueransim="${2:-$HOME/UERANSIM}"
out="$(cd "$(dirname "$0")" && pwd)/generated"
src_gnb="$ueransim/config/open5gs-gnb.yaml"
src_ue="$ueransim/config/open5gs-ue.yaml"
[ -f "$src_gnb" ] && [ -f "$src_ue" ] || { echo "找不到 $ueransim/config 下的範例設定" >&2; exit 1; }
mkdir -p "$out"

python3 - "$host_ip" "$src_gnb" "$src_ue" "$out" <<'EOF'
import sys, yaml
ip, src_gnb, src_ue, out = sys.argv[1:]
A, B = {"sst": 1, "sd": 1}, {"sst": 1, "sd": 2}
gnb = yaml.safe_load(open(src_gnb))
gnb["linkIp"] = ip
gnb["slices"] = [dict(A), dict(B)]
ue = yaml.safe_load(open(src_ue))
ue["gnbSearchList"] = [ip]
ue["sessions"] = [{"type": "IPv4", "apn": "door", "slice": A},
                  {"type": "IPv4", "apn": "cctv", "slice": B}]
ue["configured-nssai"] = [dict(A), dict(B)]  # 複本，避免 dump 出 YAML 錨點
ue["default-nssai"] = [dict(A), dict(B)]
for name, d in (("gnb.yaml", gnb), ("ue.yaml", ue)):
    yaml.safe_dump(d, open(f"{out}/{name}", "w"), sort_keys=False, allow_unicode=True)
EOF

echo "已產生："
echo "  $out/gnb.yaml   （核網主機用）"
echo "  $out/ue.yaml    （門鎖端用；Pi 上請把這個檔複製過去）"
grep -E '^(mcc|mnc|linkIp|ngapIp|gtpIp):' "$out/gnb.yaml"
grep -E "^(supi|key|op|opType):" "$out/ue.yaml"
grep -A8 '^sessions:' "$out/ue.yaml"
