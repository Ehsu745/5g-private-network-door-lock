# 第一次安裝（Windows）：建 Ubuntu VM，裝 Open5GS + UERANSIM + 邊緣辨識。只要跑一次，約 30～40 分鐘。
# 用法（PowerShell，在專案資料夾）：
#   multipass networks                                   # 找要橋接的網卡名稱，例如 "Ethernet" 或 "Wi-Fi"
#   powershell -ExecutionPolicy Bypass -File win\setup.ps1 -Network Ethernet -Bundle D:\smartlock_home.tgz
param(
  [Parameter(Mandatory = $true)][string]$Network,   # 橋接到哪張實體網卡（Pi 4 要連得到這個網段）
  [Parameter(Mandatory = $true)][string]$Bundle,    # win/pack_from_mac.sh 產生的 smartlock_home.tgz
  [string]$Name = 'core5g'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path "$PSScriptRoot\..").Path

function VM([string]$cmd) {
  multipass exec $Name -- bash -lc $cmd
  if ($LASTEXITCODE -ne 0) { throw "VM 指令失敗：$cmd" }
}
# multipass transfer 會把 C: 當成 VM 名稱，所以一律切到檔案所在資料夾用相對路徑
function ToVM([string]$file, [string]$dest) {
  Push-Location (Split-Path $file)
  try { multipass transfer (Split-Path $file -Leaf) "${Name}:$dest" } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw "傳檔失敗：$file" }
}

if (-not (Get-Command multipass -ErrorAction SilentlyContinue)) { throw '沒有 multipass，先安裝：https://canonical.com/multipass' }
$Bundle = (Resolve-Path $Bundle).Path

Write-Host '== 1/6 建 VM =='
if ((multipass list --format csv) -match "^$Name,") {
  Write-Host "VM $Name 已存在，略過建立"
  multipass start $Name
} else {
  # 橋接時 Windows 那張網卡會斷線幾秒，正常
  multipass launch 24.04 --name $Name --cpus 4 --memory 4G --disk 20G --network $Network
  if ($LASTEXITCODE -ne 0) { throw 'multipass launch 失敗' }
}

Write-Host '== 2/6 傳專案進 VM =='
$tgz = Join-Path $env:TEMP 'door-repo.tgz'
tar.exe -czf $tgz --exclude=runs --exclude=generated --exclude=__pycache__ -C $repo .
ToVM $tgz '/home/ubuntu/door-repo.tgz'
# 檔案若在 Windows 上被存成 CRLF，bash 會壞，順手轉回 LF
VM 'mkdir -p ~/5g-door-access && tar -xzf ~/door-repo.tgz -C ~/5g-door-access && rm ~/door-repo.tgz && find ~/5g-door-access -type f \( -name \*.sh -o -name Makefile -o -name \*.py -o -name \*.yaml \) -exec sed -i s/\\r$// {} +'

Write-Host '== 3/6 檢查環境、安裝 Open5GS 與 MongoDB =='
VM 'cd ~/5g-door-access && bash core/00_preflight.sh'
VM 'cd ~/5g-door-access && bash core/01_install_core.sh'

Write-Host '== 4/6 編譯 UERANSIM（約 10 分鐘）=='
VM 'cd ~/5g-door-access && bash core/02_build_ueransim.sh'

Write-Host '== 5/6 產生設定、註冊訂戶 =='
$ip = (multipass exec $Name -- bash -lc 'ip -4 -o addr show dev eth1 | awk ''{print $4}'' | cut -d/ -f1').Trim()
if (-not $ip) { throw 'eth1 沒有 IP：橋接沒成功，見 docs/setup-windows.md' }
Write-Host "VM 橋接位址 eth1 = $ip"
VM "cd ~/5g-door-access && bash core/06_slices.sh && bash core/03_make_configs.sh $ip && bash core/04_add_subscriber.sh && bash core/07_sip.sh"

Write-Host '== 6/6 邊緣辨識環境（人臉資料 + Python venv）=='
ToVM $Bundle '/home/ubuntu/smartlock_home.tgz'
VM 'mkdir -p ~/smartlock_home && tar -xzf ~/smartlock_home.tgz -C ~/smartlock_home && rm ~/smartlock_home.tgz && chmod 700 ~/smartlock_home'
VM 'sudo apt install -y python3-venv && python3 -m venv ~/smartlock_home/.venv && ~/smartlock_home/.venv/bin/pip install -q opencv-python-headless==4.11.0.86 numpy pymongo'
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m unittest discover -s tests'
VM 'cd ~/5g-door-access && SMARTLOCK_HOME=~/smartlock_home ~/smartlock_home/.venv/bin/python -c ''from doorlink.app_adapter import create; create(); print(1)'''
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m doorlink.doordb init --smartlock ~/smartlock_home'   # 邊緣端從門禁資料庫讀住戶
VM '[ -f ~/smartlock_home/door_residents.json ] && mongoimport --quiet --db door --collection residents --drop --jsonArray --file ~/smartlock_home/door_residents.json || true'   # 打包時匯出的住戶（含 enroll 新增的）
VM 'cd ~/5g-door-access && ~/smartlock_home/.venv/bin/python -m doorlink.doordb add-lock --supi imsi-999700000000001 --ip 10.45.0.200 --location 前門'

Write-Host ''
Write-Host "安裝完成。VM 位址 $ip。下一步：powershell -ExecutionPolicy Bypass -File win\start.ps1 -Pi <Pi 的 ssh 位址>"
