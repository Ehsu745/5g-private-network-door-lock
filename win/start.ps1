# 每次開工 / 展示當天（Windows）：開 VM、起 gNB 與邊緣辨識；給了 -Pi 就順便更新 Pi 4 的 ue.yaml 並重啟 UE。
# 用法（PowerShell，在專案資料夾）：
#   powershell -ExecutionPolicy Bypass -File win\start.ps1 -Pi pi4          # pi4 = ssh 設定裡的名稱或 使用者@IP
#   powershell -ExecutionPolicy Bypass -File win\start.ps1 -Local          # 沒有 Pi 4：筆電鏡頭 + VM 裡的模擬門鎖（仍走 5G）
#   powershell -ExecutionPolicy Bypass -File win\start.ps1 -Stop            # 收工
param(
  [string]$Pi = '',
  [switch]$Local,
  [switch]$Stop,
  [string]$Name = 'core5g'
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

if ($Stop) {
  if ($Pi) { ssh $Pi 'sudo pkill -x nr-ue; true' }
  Stop-Cam
  multipass stop $Name
  return
}

multipass start $Name
# 程式同步進 VM（換了新版 zip 不用重跑 setup）；檔案若在 Windows 上被存成 CRLF，bash 會壞，順手轉回 LF
$tgz = Join-Path $env:TEMP 'door-code.tgz'
tar.exe -czf $tgz --exclude=__pycache__ -C $repo doorlink win tools tests core/run_ue_netns.sh
Push-Location $env:TEMP
try { multipass transfer door-code.tgz "${Name}:/home/ubuntu/door-code.tgz" } finally { Pop-Location }
VM 'tar -xzf ~/door-code.tgz -C ~/5g-door-access && rm ~/door-code.tgz && find ~/5g-door-access/doorlink ~/5g-door-access/win ~/5g-door-access/tools ~/5g-door-access/core -type f \( -name \*.sh -o -name \*.py \) -exec sed -i s/\\r$// {} +'
$ip = Get-Eth1
$cur = (multipass exec $Name -- bash -lc 'sed -n ''s/^linkIp: *\([0-9.]*\).*/\1/p'' ~/5g-door-access/core/generated/gnb.yaml').Trim()
Write-Host "VM eth1 = $ip（設定檔裡是 $cur）"
if ($ip -ne $cur) {
  Write-Host '位址變了，重新產生 gnb.yaml / ue.yaml（訂戶資料不變）'
  VM "cd ~/5g-door-access && bash core/03_make_configs.sh $ip"
  if (-not $Pi -and -not $Local) { Write-Warning 'Pi 4 上的 ue.yaml 也要換：加 -Pi 重跑，或手動把 core/generated/ue.yaml 傳過去' }
}

# 停掉舊的；[d] 讓 pkill -f 不會比對到這行指令自己（否則整串被殺）
# -Local 的模擬門鎖（VM 裡的 nr-ue）也停：它和 Pi 4 用同一個 SUPI，兩邊同時連會互搶
VM 'pkill -x nr-gnb; pkill -f [d]oorlink.edge_server; sudo pkill -f [d]oorlink.door_client; sudo pkill -x nr-ue; sleep 1; : > ~/gnb.log; true'
VM 'cd ~/5g-door-access && bash core/06_slices.sh fw'   # iptables 重開機會消失
# Kamailio 只聽啟動當時的 IP，換網路才重啟；平常不重啟，重啟會清掉手機的註冊
VM "sudo ss -lun | grep -q '${ip}:5060' || sudo systemctl restart kamailio"
VM 'cd ~/5g-door-access && setsid nohup bash core/run_gnb.sh > ~/gnb.log 2>&1 < /dev/null &'
VM "cd ~/5g-door-access && SMARTLOCK_HOME=~/smartlock_home setsid nohup ~/smartlock_home/.venv/bin/python -m doorlink.edge_server --port 5600 --recognizer doorlink.app_adapter:create_from_db --db --liveness --cctv-port 5700 --snap-port 8080 --snap-host $ip > ~/edge.log 2>&1 < /dev/null &"
VM 'for i in $(seq 20); do grep -q NG.Setup.procedure.is.successful ~/gnb.log && ss -ltn | grep -q :5600 && exit 0; sleep 1; done; tail -5 ~/gnb.log ~/edge.log; exit 1'
Write-Host '[ OK ] gNB 連上 AMF，邊緣辨識在 5600 埠'

if ($Pi) {
  $tmp = Join-Path $env:TEMP 'door-ue'
  New-Item -ItemType Directory -Force $tmp | Out-Null
  Push-Location $tmp
  try { multipass transfer "${Name}:/home/ubuntu/5g-door-access/core/generated/ue.yaml" ue.yaml } finally { Pop-Location }
  scp (Join-Path $tmp 'ue.yaml') "${Pi}:5g-door-access/core/generated/ue.yaml"
  if ($LASTEXITCODE -ne 0) { throw 'scp 到 Pi 失敗' }
  ssh $Pi 'sudo pkill -x nr-ue; sleep 1; cd ~/5g-door-access && (sudo setsid nohup ~/UERANSIM/build/nr-ue -c core/generated/ue.yaml > ~/ue.log 2>&1 < /dev/null &); sleep 10; bash core/05_verify.sh'
  if ($LASTEXITCODE -ne 0) { throw 'Pi 4 的 UE 沒建好 PDU session，看 Pi 上的 ~/ue.log' }
}

if ($Local) {
  $win = Start-Cam $ip
  VM "cd ~/5g-door-access && bash win/local_door.sh $win"
  Write-Host ''
  Write-Host "門鎖端紀錄（看開鎖）：multipass exec $Name -- tail -f door.log"
  Write-Host "模擬門鎖斷電（情境：門鎖離線）：multipass exec $Name -- bash 5g-door-access/win/local_door.sh stop"
  Write-Host "恢復：重跑 start.ps1 -Local"
} else {
Write-Host ''
Write-Host '在 Pi 4 上（ssh pi4）開始辨識：'
Write-Host '  export SMARTLOCK_HOME=~/door_pi_gesture; PY=$SMARTLOCK_HOME/.venv/bin/python'
Write-Host '  UE=$(ip -4 -o addr | awk ''index($4, "10.45.") == 1 { sub("/.*", "", $4); print $4; exit })'
Write-Host '  CC=$(ip -4 -o addr | awk ''index($4, "10.46.") == 1 { sub("/.*", "", $4); print $4; exit })'
Write-Host '  cd ~/5g-door-access && $PY -m doorlink.door_client --mode edge --host 10.45.0.1 --source-ip $UE --cctv-host 10.46.0.1 --cctv-source-ip $CC --source camera --width 640 --count 0 --sim'
}
Write-Host "邊緣端紀錄：multipass exec $Name -- tail -f edge.log"
$owner = (multipass exec $Name -- bash -lc 'sed -n ''s/^OWNER_PASS=//p'' ~/door_sip.env').Trim()
$live = (multipass exec $Name -- bash -lc 'grep -o "http://[^ ]*/live/[^ ]*" ~/edge.log | tail -1').Trim()
Write-Host "門口即時影像（手機瀏覽器開，<SUPI> 換成 imsi-999700000000001）：$live"
Write-Host "主人手機 Linphone（和 VM 同網段）：使用 SIP 帳號，使用者名稱 owner、密碼 $owner、網域 $ip、傳輸 UDP"
