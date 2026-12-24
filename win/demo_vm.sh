#!/usr/bin/env bash
# Windows 展示（-Local：筆電鏡頭 + VM 裡的模擬門鎖），一步一步按 Enter（輸入 s 跳過該步）。
# 由 win/demo.ps1 呼叫（它先跑 start.ps1 -Local 把核網、邊緣伺服器、鏡頭、門鎖都起好），在 VM 裡執行：
#   bash win/demo_vm.sh <Windows 的 IP>          # 整套：校準 → 手機 → 情境一～五 → 選單
#   bash win/demo_vm.sh <Windows 的 IP> menu     # 直接進選單
# 情境照 mac/demo.sh；不一樣的是門鎖在 VM 裡（win/local_door.sh），「拔電」改成關掉模擬門鎖。
set -uo pipefail
cd "$(dirname "$0")/.."
WIN="${1:?要給 Windows 的 IP}"; CAM="http://$WIN:8554/"; SUPI=imsi-999700000000001
PY=~/smartlock_home/.venv/bin/python
LIVE_SPOOF=-2.0   # 報警門檻；校準會依現場調整（開門門檻固定 +2）
IP=$(ip -4 -o addr show dev eth1 | awk '{print $4}' | cut -d/ -f1)
PASS=$(sed -n s/^OWNER_PASS=//p ~/door_sip.env)

say()   { printf '\n\033[1;36m━━ %s ━━\033[0m\n' "$*"; }
ok()    { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
bad()   { printf '\033[31m[FAIL]\033[0m %s\n' "$*"; }
note()  { printf '       %s\n' "$*"; }
step()  { local a; read -r -p "$(printf '\n\033[1;33m▶ %s\033[0m（Enter 開始，s 跳過）' "$*")" a; [ "$a" != s ]; }

edge_mark() { wc -l < ~/edge.log; }
# 從某一行之後等邊緣端紀錄出現 pattern：期間把重要事件印出來（略過網頁存取），逾時回傳 1
wait_edge() {
  local mark=$1 pat=$2 end=$(( $(date +%s) + $3 )) seen=$1 n
  while [ "$(date +%s)" -lt "$end" ]; do
    n=$(edge_mark)
    if [ "$n" -gt "$seen" ]; then
      sed -n "$((seen + 1)),${n}p" ~/edge.log | grep -vE 'GET /|^(快照|即時影像)$' | sed 's/^/       /'
      sed -n "$((mark + 1)),${n}p" ~/edge.log | grep -qE "$pat" && return 0
      seen=$n
    fi
    sleep 1
  done
  return 1
}

# 主人手機：Linphone 在前景才會註冊在 Kamailio（iOS 切到背景就取消註冊，警報會 404）
phone_ok() { sudo kamctl ul show 2>/dev/null | grep -q '"AoR": *"owner'; }
sip() { $PY -m doorlink.sip "$1" | sed 's/^/       /'; }
need_phone() {
  phone_ok && return 0
  printf '\033[1;35m📱 手機 Linphone 沒在線：打開 Linphone、切到前景（最多等 %s 秒）\033[0m\n' "$1"
  note "已經在前景還是不行：把 Linphone 從多工畫面滑掉再打開，逼它重新註冊"
  for _ in $(seq "$1"); do sleep 1; phone_ok && { ok "手機已上線"; return 0; }; done
  bad "手機還是沒上線，這段的警報會送不到手機（仍會記在資料庫）"; return 1
}

start_edge() {
  pkill -f "[d]oorlink.edge_server"; sleep 1
  (SMARTLOCK_HOME=~/smartlock_home setsid nohup $PY -m doorlink.edge_server --port 5600 --recognizer doorlink.app_adapter:create_from_db --db --liveness --live-spoof $LIVE_SPOOF --cctv-port 5700 --snap-port 8080 --snap-host "$IP" > ~/edge.log 2>&1 < /dev/null &)
  for _ in $(seq 20); do ss -ltn | grep -q ":5600 " && return 0; sleep 1; done
  tail -5 ~/edge.log; return 1
}
# 邊緣伺服器重開後 door_client 不會自己重連，要跟著重起
door_up() { bash win/local_door.sh "$WIN" | sed 's/^/       /'; [ "${PIPESTATUS[0]}" = 0 ]; }

live_url() { echo "$(grep -o "http://[^ ]*/live/[^ /]*" ~/edge.log | tail -1)/$SUPI"; }
show_live() { note "門口即時影像（手機或電腦瀏覽器開）：$(live_url)"; }

# ───────────────────────── 準備 ─────────────────────────
calibrate() {
  say "前置作業：校準鏡頭位置與光線（只為 demo 現場適應，結果不擋流程）"
  step "住戶本人坐到筆電鏡頭前、正對鏡頭，維持 15 秒" || return
  # 畫面有住戶的臉：只存在 VM 的 /tmp，算完就刪
  rm -rf /tmp/calib_now
  $PY - "$CAM" /tmp/calib_now 15 <<'PY' | sed 's/^/       /'
import os, sys, time
from doorlink.sources import open_source
url, out, secs = sys.argv[1], sys.argv[2], float(sys.argv[3])
os.makedirs(out)
frames, n, end, nxt = open_source("url:" + url), 0, time.time() + secs, time.time()
while time.time() < end:
    jpeg = next(frames)[0]
    if time.time() >= nxt:
        open(f"{out}/{n:04d}.jpg", "wb").write(jpeg)
        n, nxt = n + 1, nxt + 1 / 8
print(f"錄了 {n} 張")
PY
  OUT=$(SMARTLOCK_HOME=~/smartlock_home $PY -m tools.calibrate /tmp/calib_now 2>&1); rm -rf /tmp/calib_now
  echo "$OUT" | grep -v '^LIVE_SPOOF=' | tail -12
  v=$(echo "$OUT" | sed -n 's/^LIVE_SPOOF=//p')
  if [ -n "$v" ]; then
    LIVE_SPOOF=$v
    start_edge && door_up && ok "邊緣伺服器套用報警門檻 $LIVE_SPOOF"
  else
    bad "校準沒算出結果，沿用報警門檻 $LIVE_SPOOF，繼續"
  fi
}

phone() {
  say "主人手機"
  note "Linphone（Use SIP account）：使用者 owner／密碼 $PASS／網域 $IP／UDP，關掉 Publish presence"
  show_live
  printf '\n\033[1;35m📱 從現在開始到「展示結束」，Linphone 要一直開在前景（關掉自動鎖定）\033[0m\n'
  need_phone 60 && sip "門禁系統上線：從現在起請讓 Linphone 保持在前景，直到收到「展示結束」"
}

enroll() {
  say "新增住戶（拍 30 張，寫進門禁資料庫；現有住戶不動）"
  local who role
  read -r -p "名字（英文、數字、減號；已存在就是補拍）：" who
  read -r -p "能開門嗎？（Enter = 能，g = 訪客只認不開）：" role
  [ "$role" = g ] && role=guest || role=master
  SMARTLOCK_HOME=~/smartlock_home $PY -m doorlink.enroll "$who" --role "$role" --source "url:$CAM" || return
  start_edge && door_up && ok "邊緣伺服器已讀入新住戶"
}

# ───────────────────────── 情境（每個都能單獨跑）─────────────────────────
s1() {
  step "情境一：證明走 5G 專網——兩條切片、GTP-U 封包" || return
  sudo ip netns exec ue5g ip -4 -o addr | awk '$4 ~ /^10\.4[56]\./ { print "       " $2 " " $4 }'
  note "門禁 10.45.0.200（核網為這張 SIM 卡固定的位址）、影像 10.46.x：兩條切片"
  note "核網上抓 gNB↔UPF 的 GTP-U 封包（門鎖的畫面被 5G 封裝後的樣子）："
  sudo timeout 5 tcpdump -i lo -n -c 5 udp port 2152 2>/dev/null | sed 's/^/       /'
}

s2() {
  step "情境二：住戶本人開門（坐到筆電鏡頭前）" || return
  # 看每張畫面的判定，不看模擬門鎖的「開鎖」字樣：門已經開著時一直被判定開門只會續時間，不會再印「開鎖」
  local D end; D=$(wc -l < ~/door.log); end=$(( $(date +%s) + 40 ))
  while [ "$(date +%s)" -lt "$end" ]; do tail -n +$((D + 1)) ~/door.log | grep -q unlock=1 && break; sleep 1; done
  if tail -n +$((D + 1)) ~/door.log | grep -q unlock=1; then
    sleep 3
    ok "開門！這段時間有 $(tail -n +$((D + 1)) ~/door.log | grep -c unlock=1) 張畫面判定為住戶本人、真人"
    note "最近 50 張平均延遲：$(grep e2e ~/door.log | tail -50 | awk '{s+=$3} END{printf "%.1f ms", s/NR}')（鏡頭→5G→邊緣辨識→回到門鎖）"
  else
    bad "40 秒內沒開門：正對鏡頭、臉前方補光、燈不要在背後"
  fi
}

s3() {
  local M; M=$(edge_mark)   # 提示出現前就記位置：先動手再按 Enter 也抓得到
  need_phone 30
  step "情境三：陌生人在門口 → 手機通知、監視畫面變清楚（不鎖門）" || return
  note "請沒登記的人站到鏡頭前 2～3 秒再走開（走開 2 秒後才結算通知；站著不走則 10 秒結算一次）"
  wait_edge "$M" "SIP 通知 stranger" 60 && ok "已通知手機（附快照）；即時影像這 60 秒變成 640 寬、每秒 10 張" || bad "60 秒內沒偵測到陌生人"
  note "陌生人進出幾次都不會鎖門，住戶照樣進得去；只有長相很像住戶的人反覆試才算失敗"
}

s4() {
  need_phone 30
  step "情境四：拿住戶的照片貼近鏡頭（本人不要入鏡）" || return
  local M; M=$(edge_mark)   # 按 Enter 後才記：提示前若本人被誤判假臉，不能算成這一段的結果
  wait_edge "$M" "SIP 通知 spoof" 60 && ok "判定為照片／螢幕，不開門，已通知手機" || { bad "60 秒內沒判定為假臉"; return; }
  step "接著連試：照片拿開 2 秒以上再拿回來，重複到鎖定（剛才那次算第 1 次，共 5 次）" || return
  wait_edge "$M" "SIP 通知 lockout" 120 && ok "60 秒內 5 次照片假冒 → 這扇門鎖 5 分鐘，已通知手機" || bad "2 分鐘內沒鎖定"
  if step "解除鎖定（重開邊緣伺服器與門鎖程式，約 15 秒）"; then
    start_edge && door_up && ok "已解除"
    note "邊緣伺服器重開，即時影像網址換了，重新打開："; show_live
  fi
}

s5() {
  need_phone 30
  step "情境五：門鎖斷電（關掉模擬門鎖的 5G 模組與程式，等同被拆）" || return
  local M; M=$(edge_mark)
  bash win/local_door.sh stop | sed 's/^/       /'
  wait_edge "$M" "SIP 通知 lock_offline" 40 && ok "約 10 秒內發現門鎖離線，已通知手機" || bad "40 秒內沒偵測到離線"
  step "恢復供電（門鎖重新連上 5G）" || return
  M=$(edge_mark)
  door_up && wait_edge "$M" "SIP 通知 lock_online" 40 && ok "門鎖恢復，已通知手機" || bad "沒收到恢復通知"
  note "斷線時即時影像被中斷，重新打開："; show_live
}

finish() {
  say "展示結束"
  phone_ok && sip "展示結束：Linphone 可以切到背景或關閉"
  printf '\033[1;35m📱 Linphone 可以切到背景或關閉了\033[0m\n'
}

menu() {
  local c
  while true; do
    say "單項選單（系統保持運作，選完回到這裡）"
    note "1 情境一：5G 專網證明        2 情境二：住戶開門"
    note "3 情境三：陌生人通知          4 情境四：照片假冒與鎖定"
    note "5 情境五：門鎖斷電與恢復"
    note "e 新增住戶    c 重新校準    t 送測試訊息到手機    v 即時影像網址    i 顯示 Linphone 設定"
    note "r 重開門鎖程式    q 結束（回到 Windows，會問要不要關 VM）"
    read -r -p "$(printf '\033[1;33m選哪一項？\033[0m ')" c
    case "$c" in
      1) s1 ;; 2) s2 ;; 3) s3 ;; 4) s4 ;; 5) s5 ;;
      e) enroll ;;
      c) calibrate ;;
      t) need_phone 30 && sip "測試訊息：門禁系統運作中" ;;
      v) show_live ;;
      i) note "Linphone：使用者 owner／密碼 $PASS／網域 $IP／UDP"; note "報警門檻：$LIVE_SPOOF（開門門檻固定 +2）" ;;
      r) door_up && ok "門鎖程式已重開" ;;
      q) finish; return ;;
      *) note "沒有這一項" ;;
    esac
  done
}

case "${2:-all}" in
  menu) menu ;;
  all)  calibrate; phone
        s1; s2; s3; s4; s5
        if step "進入單項選單（教授想再看哪一項就選哪一項；s 直接結束）"; then menu; else finish; fi ;;
  *)    echo "用法：bash win/demo_vm.sh <Windows IP> [menu]"; exit 1 ;;
esac
