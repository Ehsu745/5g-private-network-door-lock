#!/usr/bin/env bash
# 展示用：從開機到所有情境，一步一步按 Enter（輸入 s 跳過該步）。
# 用法：bash mac/demo.sh          # 整套；跑完可進選單單獨重看某一項
#       bash mac/demo.sh up       # 只做準備（開核網、門鎖上線、校準、手機），然後進選單
#       bash mac/demo.sh menu     # 系統已經在跑：直接進選單，單獨看某一項
#       bash mac/demo.sh down     # 只收工（停服務；要不要關 Pi 和 VM 會再問）
# 前提：mac/setup.sh 跑過；Mac、Pi、主人手機都連同一個熱點；Pi 已開機（ssh pi 連得上）。
set -uo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && . ./.env   # PI=帳號@主機 等本機設定（不進 git，範本見 .env.example）
NAME="${VM_NAME:-core5g}"; PI="${PI:?在 .env 設定 PI=帳號@主機（見 .env.example）}"; SUPI=imsi-999700000000001
SRC="${DOOR_SRC:-rpicam}"   # 門鎖鏡頭：rpicam 排線相機（12/20 起）；USB 鏡頭用 DOOR_SRC=camera
LIVE_SPOOF=-2.0   # 報警門檻；前置校準會依現場調整（開門門檻固定 +2）

say()   { printf '\n\033[1;36m━━ %s ━━\033[0m\n' "$*"; }
ok()    { printf '\033[32m[ OK ]\033[0m %s\n' "$*"; }
bad()   { printf '\033[31m[FAIL]\033[0m %s\n' "$*"; }
note()  { printf '       %s\n' "$*"; }
step()  { local a; read -r -p "$(printf '\n\033[1;33m▶ %s\033[0m（Enter 開始，s 跳過）' "$*")" a; [ "$a" != s ]; }
VM()    { ssh -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR "ubuntu@$VMIP" "$@"; }
P()     { ssh -o LogLevel=ERROR "$PI" "$@"; }

vm_ip() { multipass info "$NAME" --format json | python3 -c "import json,sys; print(json.load(sys.stdin)['info']['$NAME']['ipv4'][0])"; }
eth1()  { VM "ip -4 -o addr show dev eth1 | awk '{print \$4}' | cut -d/ -f1"; }

# 從某一行之後等邊緣端紀錄出現 pattern：期間把重要事件印出來（略過網頁存取），逾時回傳 1
wait_edge() {
  local mark=$1 pat=$2 secs=$3 end=$(( $(date +%s) + $3 )) seen=$1 n
  while [ "$(date +%s)" -lt "$end" ]; do
    n=$(VM 'wc -l < ~/edge.log')
    if [ "$n" -gt "$seen" ]; then
      VM "sed -n '$((seen + 1)),${n}p' ~/edge.log" | grep -vE 'GET /|^(快照|即時影像)$' | sed 's/^/       /'
      VM "sed -n '$((mark + 1)),${n}p' ~/edge.log" | grep -qE "$pat" && return 0
      seen=$n
    fi
    sleep 1
  done
  return 1
}
edge_mark() { VM 'wc -l < ~/edge.log'; }

# 主人手機：Linphone 在前景才會註冊在 Kamailio（iOS 切到背景就取消註冊，警報會 404）
phone_ok() { VM 'sudo kamctl ul show 2>/dev/null' | grep -q '"AoR": *"owner'; }
sip() { VM "cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m doorlink.sip '$1'" | sed 's/^/       /'; }
# 等手機上線；等不到只提醒，不擋流程
need_phone() {
  phone_ok && return 0
  printf '\033[1;35m📱 手機 Linphone 沒在線：打開 Linphone、切到前景（最多等 %s 秒）\033[0m\n' "$1"
  note "已經在前景還是不行：把 Linphone 從多工畫面滑掉再打開，逼它重新註冊"
  note "（Kamailio 重啟過，手機自己還以為連著）"
  for _ in $(seq "$1"); do sleep 1; phone_ok && { ok "手機已上線"; return 0; }; done
  bad "手機還是沒上線，這段的警報會送不到手機（仍會記在資料庫）"; return 1
}

start_edge() {
  VM 'pkill -f "[d]oorlink.edge_server"; sleep 1; true'
  VM "cd ~/5g-door-access && (SMARTLOCK_HOME=~/smartlock_home setsid nohup ~/smartlock_home/.venv/bin/python -m doorlink.edge_server --port 5600 --recognizer doorlink.app_adapter:create_from_db --db --liveness --live-spoof $LIVE_SPOOF --cctv-port 5700 --snap-port 8080 --snap-host $IP > ~/edge.log 2>&1 < /dev/null &)"
  for _ in $(seq 20); do VM 'ss -ltn | grep -q ":5600 "' && return 0; sleep 1; done
  VM 'tail -5 ~/edge.log'; return 1
}

# 停止和啟動分兩次 ssh：同一行裡 pkill -f 會比對到 ssh 自己的指令列
# Pi 插著 USB 繼電器（/dev/ttyUSB0）就開真的電子鎖 3 秒（電磁鎖不能久通電），沒插就用文字模擬
start_door() {
  P 'pkill -f "[d]oor_loop.sh|[d]oorlink.door_client"; true'
  P 'L=--sim; [ -e /dev/ttyUSB0 ] && L="--relay /dev/ttyUSB0 --unlock-seconds 3"; cd ~/5g-door-access && setsid -f bash core/door_loop.sh --source '"$SRC"' --width 640 --count 0 $L > ~/door.log 2>&1 < /dev/null'
}

# 會問 Pi 的密碼。先殺掉舊的看門狗，免得兩隻互相重開 UE。
# 腳本名拆成 ${w}dog.sh：遠端指令列裡就沒有完整檔名，pkill -f 不會殺到這條 ssh 自己
start_ue() {
  ssh -t -o LogLevel=ERROR "$PI" 'sudo -v && sudo pkill -f "[u]e_watchdog"; sudo pkill -x nr-ue; w=core/ue_watch; cd ~/5g-door-access && sudo setsid -f bash ${w}dog.sh > ~/watchdog.log 2>&1 < /dev/null; sleep 1'
  for _ in $(seq 30); do P 'cd ~/5g-door-access && bash core/05_verify.sh' >/dev/null 2>&1 && break; sleep 1; done
  P 'cd ~/5g-door-access && bash core/05_verify.sh 2>&1 | grep -E "OK|FAIL"' | sed 's/^/       /'
  P 'ip -4 -o addr | grep -q " 10\.45\."'
}

down() {
  say "收工"
  VMIP=$(vm_ip 2>/dev/null) || VMIP=""
  P 'pkill -f "[d]oor_loop.sh|[d]oorlink.door_client"; true' 2>/dev/null
  [ -n "$VMIP" ] && VM 'pkill -f "[d]oorlink.edge_server"; pkill -x nr-gnb; true'
  ok "門鎖程式、邊緣伺服器、基地台已停"
  local a
  note "v：只關 VM（Pi 保持開機，下次不用再等它開機、鏡頭）"
  note "y：Pi 和 VM 都關"
  note "直接 Enter：都不關"
  read -r -p "$(printf '\033[1;33m要關機嗎？\033[0m ')" a
  case "$a" in
    y) echo "關 Pi（會問 Pi 的密碼；Ctrl+C 可略過）"
       ssh -t -o LogLevel=ERROR "$PI" 'sudo pkill -f "[u]e_watchdog"; sudo pkill -x nr-ue; sudo poweroff' 2>/dev/null
       multipass stop "$NAME" && ok "VM 已關機" ;;
    v) multipass stop "$NAME" && ok "VM 已關機；Pi 保持開機（看門狗連不到基地台會一直重試，無害）" ;;
    *) note "Pi 和 VM 都保持開機" ;;
  esac
  note "下次直接 bash mac/demo.sh：VM 沒開會自動開，服務會全部重起"
}

live_url() { echo "$(VM 'grep -o "http://[^ ]*/live/[^ /]*" ~/edge.log | tail -1')/$SUPI"; }
# 用 Mac 的預設瀏覽器打開門口即時影像。邊緣伺服器重開（網址代碼換新）或門鎖斷線超過 10 秒（串流被關、瀏覽器不會自己重連）後都要重開
show_live() { LIVE=$(live_url); note "即時影像：$LIVE"; open "$LIVE"; }

# ───────────────────────── 準備 ─────────────────────────
prep_core() {
  say "0. 開核網 VM、對上目前的熱點"
  multipass start "$NAME" || exit 1
  VMIP=$(vm_ip) || { bad "拿不到 VM 位址"; exit 1; }
  MAC=$(ipconfig getifaddr en0 || true)
  # 每次都重新向熱點要位址：iPhone 熱點都是 172.20.10.x，換熱點看網段看不出來，沿用舊位址會跟別台撞（12/22 掉 72% 封包）
  OLD=$(eth1)
  VM 'sudo ip neigh flush dev eth1; sudo networkctl reconfigure eth1'
  for _ in $(seq 20); do sleep 1; IP=$(eth1); [ -n "$IP" ] && [ "${IP%.*}" = "${MAC%.*}" ] && break; done
  [ -n "$OLD" ] && [ "$IP" != "$OLD" ] && note "VM 位址從 $OLD 變成 $IP：兩支手機的 Linphone Domain 要改成 $IP"
  [ -n "$IP" ] || { bad "VM 的 eth1 沒有 IP：確認 Mac 連著熱點"; exit 1; }
  ok "Mac $MAC，VM $IP"

  CUR=$(VM "sed -n 's/^linkIp: *\([0-9.]*\).*/\1/p' ~/5g-door-access/core/generated/gnb.yaml")
  [ "$IP" != "$CUR" ] && { note "位址變了（設定檔是 $CUR），重新產生 gNB／UE 設定"; VM "cd ~/5g-door-access && bash core/03_make_configs.sh $IP >/dev/null"; }

  rsync -a --exclude __pycache__ doorlink tools tests "ubuntu@$VMIP:5g-door-access/"   # VM 跟這台 Mac 的程式保持一致
  VM 'pkill -x nr-gnb; pkill -x nr-ue; sleep 1; : > ~/gnb.log; true'
  VM 'cd ~/5g-door-access && bash core/06_slices.sh fw >/dev/null'
  # Kamailio 只聽啟動當時的 IP，換網路才要重啟；重啟會清掉手機的註冊（只存在記憶體），手機不會馬上重新註冊
  VM "sudo ss -lun | grep -q '$IP:5060'" || { note "Kamailio 沒在聽 $IP，重啟（手機要重新連線）"; VM 'sudo systemctl restart kamailio'; }
  VM 'cd ~/5g-door-access && (setsid nohup bash core/run_gnb.sh > ~/gnb.log 2>&1 < /dev/null &)'
  for _ in $(seq 20); do VM 'grep -q "NG Setup procedure is successful" ~/gnb.log' && break; sleep 1; done
  VM 'grep -q "NG Setup procedure is successful" ~/gnb.log' && ok "基地台（gNB）連上 5G 核心網路" || { bad "gNB 沒連上 AMF"; VM 'tail -5 ~/gnb.log'; exit 1; }
  start_edge && ok "邊緣辨識伺服器啟動（活體偵測、影像切片、快照）" || exit 1
  PASS=$(VM 'sed -n s/^OWNER_PASS=//p ~/door_sip.env')
  LIVE=$(live_url)
}

prep_pi() {
  say "1. Pi 門鎖上線"
  P hostname >/dev/null || { bad "ssh $PI 連不上：Pi 開機了嗎？跟 Mac 同一個熱點嗎？"; exit 1; }
  rsync -aR --exclude __pycache__ doorlink tools/record.py win/cam_server.py core/05_verify.sh core/ue_watchdog.sh core/door_loop.sh "$PI:5g-door-access/"
  scp -q -3 "ubuntu@$VMIP:5g-door-access/core/generated/ue.yaml" "$PI:5g-door-access/core/generated/ue.yaml"
  echo "啟動 Pi 的 5G 模組（輸入 Pi 的密碼）："
  start_ue && ok "門鎖拿到兩條切片" || { bad "門鎖沒連上 5G，看 ssh $PI tail /tmp/ue.log"; exit 1; }
}

calibrate() {
  say "前置作業：校準鏡頭位置與光線（只為 demo 現場適應，結果不擋流程）"
  if step "住戶本人站到鏡頭前、正對鏡頭，維持 15 秒"; then
    P 'pkill -f "[d]oor_loop.sh|[d]oorlink.door_client"; true'   # 門鎖程式佔著鏡頭，校準完再開回來
    wait_camera || { door_up; return; }
    P "rm -rf /tmp/calib_now && SMARTLOCK_HOME=~/door_pi_gesture ~/door_pi_gesture/.venv/bin/python ~/5g-door-access/tools/record.py /tmp/calib_now 15 3 $SRC" | sed 's/^/       /'
    # 畫面有住戶的臉：只在 Pi→VM 間傳，算完兩邊都刪
    P 'tar cf - -C /tmp calib_now && rm -rf /tmp/calib_now' | VM 'rm -rf /tmp/calib_now && tar xf - -C /tmp'
    OUT=$(VM 'cd ~/5g-door-access && SMARTLOCK_HOME=~/smartlock_home ~/smartlock_home/.venv/bin/python -m tools.calibrate /tmp/calib_now 2>&1; rm -rf /tmp/calib_now')
    echo "$OUT" | grep -v '^LIVE_SPOOF=' | tail -12
    v=$(echo "$OUT" | sed -n 's/^LIVE_SPOOF=//p')
    if [ -n "$v" ]; then
      LIVE_SPOOF=$v; start_edge && ok "邊緣伺服器套用報警門檻 $LIVE_SPOOF"
      LIVE=$(live_url)
      [ "${IN_MENU:-}" ] && { door_up; show_live; return; }
    else
      bad "校準沒算出結果，沿用報警門檻 $LIVE_SPOOF，繼續"
    fi
  fi
  door_up
}

# 鏡頭沒出現就錄影或起門鎖程式會直接失敗。USB 鏡頭剛開機要一陣子才出現（12/16 晚了約 1 分鐘）
cam_ok() {
  if [ "$SRC" = rpicam ]; then P 'rpicam-hello --list-cameras 2>&1 | grep -q "^0 :"'
  else P 'ls /dev/v4l/by-id/ 2>/dev/null | grep -q .'; fi
}
wait_camera() {
  cam_ok && return 0
  echo "等 Pi 認到鏡頭（最多 30 秒）…"
  for _ in $(seq 30); do sleep 1; cam_ok && { ok "鏡頭就緒"; return 0; }; done
  if [ "$SRC" = rpicam ]; then bad "Pi 認不到排線相機：關機後重插排線，再開機"
  else bad "Pi 認不到 USB 鏡頭：拔掉鏡頭的 USB 重新插好"; fi
  return 1
}

# 新增住戶：門鎖程式先讓出鏡頭，Pi 開一個只給 VM 讀的快照服務，VM 上拍 30 張寫進資料庫，再重啟邊緣伺服器讀新名單
enroll() {
  say "新增住戶（用門口鏡頭拍 30 張，寫進門禁資料庫；現有住戶不動）"
  local who role pip
  read -r -p "名字（英文、數字、減號；已存在就是補拍）：" who
  [[ "$who" =~ ^[A-Za-z0-9-]+$ ]] || { bad "名字只能用英文、數字、減號"; return; }
  read -r -p "能開門嗎？（Enter = 能，g = 訪客只認不開）：" role
  [ "$role" = g ] && role=guest || role=master
  pip=$(P "hostname -I | cut -d' ' -f1")
  P 'pkill -f "[d]oor_loop.sh|[d]oorlink.door_client"; pkill -f "[c]am_server.py"; true'
  P "cd ~/5g-door-access && SMARTLOCK_HOME=~/door_pi_gesture setsid -f ~/door_pi_gesture/.venv/bin/python win/cam_server.py --camera $SRC --allow $IP > /tmp/cam.log 2>&1 < /dev/null"
  sleep 5
  note "請 $who 站到鏡頭前，正對鏡頭再慢慢左右、上下轉頭（約 20 秒）"
  VM "cd ~/5g-door-access && SMARTLOCK_HOME=~/smartlock_home ~/smartlock_home/.venv/bin/python -m doorlink.enroll $who --role $role --source url:http://$pip:8554/"
  P 'pkill -f "[c]am_server.py"; true'
  start_edge && door_up && ok "邊緣伺服器已讀入新住戶，門鎖程式重新上線"
}

door_up() {
  wait_camera
  local M; M=$(edge_mark); start_door
  wait_edge "$M" "影像連線" 20 || { bad "門鎖程式沒連上"; P 'tail -3 ~/door.log' | sed 's/^/       /'; return 1; }
  sleep 3   # 連上後馬上掛掉（例如鏡頭打不開）也會先印「連線」，等一下再確認
  if P 'pgrep -f "[d]oor_loop.sh|[d]oorlink.door_client" >/dev/null'; then
    ok "門鎖程式連上邊緣伺服器（門禁＋影像兩條切片都認出是 $SUPI）"
  else
    bad "門鎖程式連上後又掛掉了，原因："; P 'tail -2 ~/door.log' | sed 's/^/       /'; return 1
  fi
}

phone() {
  say "2. 主人手機"
  note "Linphone（Use SIP account）：使用者 owner／密碼 $PASS／網域 $IP／UDP，關掉 Publish presence"
  show_live
  printf '\n\033[1;35m📱 從現在開始到「展示結束」，Linphone 要一直開在前景（關掉自動鎖定）\033[0m\n'
  need_phone 60 && sip "門禁系統上線：從現在起請讓 Linphone 保持在前景，直到收到「展示結束」"
}

# 系統已經在跑（選單模式）：不重開任何東西，只把位址、密碼、網址、目前的報警門檻讀回來
load_state() {
  VMIP=$(vm_ip 2>/dev/null) || { bad "VM 沒開：先跑 bash mac/demo.sh up"; exit 1; }
  IP=$(eth1); PASS=$(VM 'sed -n s/^OWNER_PASS=//p ~/door_sip.env')
  VM 'ss -ltn | grep -q ":5600 "' || { bad "邊緣伺服器沒在跑：先跑 bash mac/demo.sh up"; exit 1; }
  LIVE=$(live_url)
  v=$(VM 'grep -o "假臉 ≤ [-+0-9.]*" ~/edge.log | head -1' | grep -o '[-+0-9.]*$'); [ -n "$v" ] && LIVE_SPOOF=$v
  P 'pgrep -f "[d]oor_loop.sh|[d]oorlink.door_client" >/dev/null' || bad "Pi 上的門鎖程式沒在跑：選單選 r 重開"
}

# ───────────────────────── 情境（每個都能單獨跑）─────────────────────────
s1() {
  step "情境一：證明走 5G 專網——兩條切片、GTP-U 封包" || return
  P 'cd ~/5g-door-access && bash core/05_verify.sh 2>&1 | grep -E "OK|FAIL"' | sed 's/^/       /'
  note "核網上抓 gNB↔UPF 的 GTP-U 封包（門鎖的畫面被 5G 封裝後的樣子）："
  VM 'sudo timeout 5 tcpdump -i lo -n -c 5 udp port 2152 2>/dev/null' | sed 's/^/       /'
}

s2() {
  step "情境二：住戶本人開門（站到鏡頭前，鏡頭約與眼睛同高）" || return
  # 看每張畫面的判定，不看模擬門鎖的「開鎖」字樣：門已經開著時一直被判定開門只會續時間，不會再印「開鎖」
  local D end; D=$(P 'wc -l < ~/door.log'); end=$(( $(date +%s) + 40 ))
  while [ "$(date +%s)" -lt "$end" ]; do
    P "tail -n +$((D + 1)) ~/door.log | grep -q unlock=1" && break; sleep 1
  done
  if P "tail -n +$((D + 1)) ~/door.log | grep -q unlock=1"; then
    sleep 3
    ok "開門！這段時間有 $(P "tail -n +$((D + 1)) ~/door.log | grep -c unlock=1") 張畫面判定為住戶本人、真人"
    note "最近 50 張平均延遲：$(P "grep e2e ~/door.log | tail -50 | awk '{s+=\$3} END{printf \"%.1f ms\", s/NR}'")（攝影機→5G→邊緣辨識→回到門鎖）"
  else
    bad "40 秒內沒開門：鏡頭擺正、正對臉、燈不要在背後"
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
    start_edge && start_door && sleep 5 && ok "已解除"
    note "邊緣伺服器重開，即時影像網址換了，重新打開："; show_live
  fi
}

s5() {
  local M; M=$(edge_mark)   # 提示出現前就記位置：先拔電再按 Enter 也抓得到
  need_phone 30
  step "情境五：直接拔掉 Pi 的電源（模擬門鎖被拆）" || return
  wait_edge "$M" "SIP 通知 lock_offline" 40 && ok "約 10 秒內發現門鎖離線，已通知手機" || bad "40 秒內沒偵測到離線"
  step "插回電源，等它開機重新上線（約 1～2 分鐘）" || return
  echo "等 Pi 開機…"
  for _ in $(seq 60); do P true 2>/dev/null && break; sleep 3; done
  echo "啟動 Pi 的 5G 模組（輸入 Pi 的密碼）："
  if start_ue; then
    M=$(edge_mark); start_door
    wait_edge "$M" "SIP 通知 lock_online" 40 && ok "門鎖恢復，已通知手機" || bad "沒收到恢復通知"
    note "斷線時即時影像被中斷，重新打開："; show_live
  else
    bad "門鎖沒連上 5G"
  fi
}

finish() {
  say "展示結束"
  phone_ok && sip "展示結束：Linphone 可以切到背景或關閉"
  printf '\033[1;35m📱 Linphone 可以切到背景或關閉了\033[0m\n'
}

# ───────────────────────── 選單：單獨看某一項 ─────────────────────────
menu() {
  local c; IN_MENU=1
  while true; do
    say "單項選單（系統保持運作，選完回到這裡）"
    note "1 情境一：5G 專網證明        2 情境二：住戶開門"
    note "3 情境三：陌生人通知          4 情境四：照片假冒與鎖定"
    note "5 情境五：拔電與恢復"
    note "c 重新校準    e 新增住戶（人臉）    t 送測試訊息到手機    v 重開即時影像    i 顯示 Linphone 設定"
    note "r 重開 Pi 上的門鎖程式    q 離開選單（不收工）    d 收工（關機另外問）"
    read -r -p "$(printf '\033[1;33m選哪一項？\033[0m ')" c
    case "$c" in
      1) s1 ;; 2) s2 ;; 3) s3 ;; 4) s4 ;; 5) s5 ;;
      c) calibrate ;;
      e) enroll ;;
      t) need_phone 30 && sip "測試訊息：門禁系統運作中" ;;
      v) show_live ;;
      i) note "Linphone：使用者 owner／密碼 $PASS／網域 $IP／UDP"; note "即時影像：$LIVE"; note "報警門檻：$LIVE_SPOOF（開門門檻固定 +2）" ;;
      r) door_up ;;
      q) finish; return ;;
      d) finish; down; exit ;;
      *) note "沒有這一項" ;;
    esac
  done
}

case "${1:-all}" in
  down) down ;;
  menu) load_state; menu ;;
  up)   prep_core; prep_pi; calibrate; phone; menu ;;
  all)  prep_core; prep_pi; calibrate; phone
        s1; s2; s3; s4; s5
        if step "進入單項選單（教授想再看哪一項就選哪一項；s 直接到收工）"; then menu
        else finish; step "收工（停服務；要不要關機會再問）" && down; fi ;;
  *)    echo "用法：bash mac/demo.sh [up|menu|down]"; exit 1 ;;
esac
