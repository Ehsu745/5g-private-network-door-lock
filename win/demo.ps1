# 展示（Windows，沒有 Pi 4：筆電鏡頭 + VM 裡的模擬門鎖，仍走 5G）：開好全部服務，然後一步一步按 Enter 演情境。
# 用法（PowerShell，在專案資料夾）：
#   powershell -ExecutionPolicy Bypass -File win\demo.ps1          # 整套：校準 → 手機 → 情境一～五 → 選單
#   powershell -ExecutionPolicy Bypass -File win\demo.ps1 -Menu    # 跳過整套，直接進選單（新增住戶也在選單裡）
param(
  [switch]$Menu,
  [string]$Name = 'core5g'
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"

& "$PSScriptRoot\start.ps1" -Local -Name $Name
$ip = Get-Eth1
$win = (Find-NetRoute -RemoteIPAddress $ip | Select-Object -First 1).IPAddress
$mode = if ($Menu) { 'menu' } else { 'all' }
# 情境腳本在 VM 裡跑（和 Mac 版 mac/demo.sh 同一套 bash），這裡只負責開好服務和收工
multipass exec $Name -- bash /home/ubuntu/5g-door-access/win/demo_vm.sh $win $mode

Write-Host ''
$a = Read-Host '收工：要關掉筆電鏡頭和 VM 嗎？（y = 關，Enter = 保持開著）'
if ($a -eq 'y') { & "$PSScriptRoot\start.ps1" -Stop -Name $Name; Write-Host '已關機。下次直接再跑 demo.ps1' }
