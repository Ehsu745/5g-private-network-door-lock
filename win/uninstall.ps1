# 移除本專案在 Windows 上裝的所有東西（Windows 專用）。執行後無法復原。
#   1. Pi 4 上的 nr-ue（有給 -Pi 才停）
#   2. Multipass VM core5g（核網、UERANSIM、邊緣辨識、人臉資料、門禁資料庫、SIP 帳號全在裡面）
#   3. Hyper-V 為橋接建的外部虛擬交換器（沒有其他 VM 在用、而且是系統管理員才刪）
#   4. 暫存檔、本機備案模式的人臉資料（-SmartlockHome，預設 D:\smartlock_home）
#   5. 專案資料夾本身、zip 解開時旁邊的檔案（smartlock_home.tgz、說明文件、一鍵移除.bat、一鍵Demo.bat、期末成果發表）；資料夾空了就一起刪
# 不動：Multipass / VirtualBox 程式本身（要移除請到「設定 → 應用程式」）、SSH 金鑰、Pi 4 上的檔案。
# 用法：雙擊 zip 最外層的「一鍵移除.bat」，或在 PowerShell（專案資料夾）：
#   powershell -ExecutionPolicy Bypass -File win\uninstall.ps1 [-Pi 帳號@主機]
param(
  [string]$Pi = '',
  [string]$Name = 'core5g',
  [string]$SmartlockHome = $(if ($env:SMARTLOCK_HOME) { $env:SMARTLOCK_HOME } else { 'D:\smartlock_home' })
)
$ErrorActionPreference = 'Continue'   # 某一步失敗也要繼續刪其他的
$repo = (Resolve-Path "$PSScriptRoot\..").Path
$parent = Split-Path $repo

Write-Host "即將刪除：VM $Name、$repo、$parent\smartlock_home.tgz、$SmartlockHome（若是人臉資料夾）"
Write-Host '5 秒後開始，要取消請按 Ctrl+C'
Start-Sleep 5

if ($Pi) {
  Write-Host '== 停 Pi 4 的 UE =='
  ssh $Pi 'sudo pkill -x nr-ue; true'
}

# -Local 的鏡頭程式還開著的話，.venv 裡的 python.exe 被占用，專案資料夾會刪不掉
$camPid = Join-Path $env:TEMP 'door-cam.pid'
if (Test-Path $camPid) { Stop-Process -Id (Get-Content $camPid) -ErrorAction SilentlyContinue }

Write-Host '== 刪 VM =='
if ((Get-Command multipass -ErrorAction SilentlyContinue) -and ((multipass list --format csv) -match "^$Name,")) {
  multipass stop $Name 2>$null
  multipass delete --purge $Name
  if ($LASTEXITCODE -ne 0) { Write-Warning "VM $Name 刪除失敗，手動執行：multipass delete --purge $Name" }
} else { Write-Host "沒有 VM $Name，略過" }

Write-Host '== Hyper-V 橋接交換器 =='
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrator')
if (Get-Command Get-VMSwitch -ErrorAction SilentlyContinue) {
  foreach ($sw in Get-VMSwitch -SwitchType External -ErrorAction SilentlyContinue | Where-Object Name -like 'ExtSwitch*') {
    $used = Get-VM -ErrorAction SilentlyContinue | Get-VMNetworkAdapter | Where-Object SwitchName -eq $sw.Name
    if ($used) { Write-Host "$($sw.Name) 還有其他 VM 在用，保留" }
    elseif (-not $admin) { Write-Warning "$($sw.Name) 要系統管理員才能刪，或保留不影響使用" }
    else { Remove-VMSwitch -Name $sw.Name -Force; Write-Host "已刪 $($sw.Name)（網路會斷幾秒）" }
  }
} else { Write-Host '沒有 Hyper-V（或用 VirtualBox），略過' }

Write-Host '== 防火牆規則 =='
# 只有照操作步驟手動加過才會有（-Local 的鏡頭埠 8554）；要系統管理員
Remove-NetFirewallRule -DisplayName '5g-door cam' -ErrorAction SilentlyContinue

Write-Host '== 暫存檔 =='
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $env:TEMP 'door-repo.tgz'), (Join-Path $env:TEMP 'door-code.tgz'), (Join-Path $env:TEMP 'door-ue'), $camPid, (Join-Path $env:TEMP 'door-cam.log*')

Write-Host '== 本機備案模式的人臉資料 =='
# 只刪看得出是 smartlock 資料的資料夾，避免 -SmartlockHome 打錯刪到別的東西
if ((Test-Path $SmartlockHome) -and ((Test-Path "$SmartlockHome\id_map.txt") -or (Test-Path "$SmartlockHome\face_feats.npz"))) {
  Remove-Item -Recurse -Force $SmartlockHome
  Write-Host "已刪 $SmartlockHome"
} else { Write-Host "$SmartlockHome 不存在或不是人臉資料夾，略過" }
if ($env:SMARTLOCK_HOME) { [Environment]::SetEnvironmentVariable('SMARTLOCK_HOME', $null, 'User') }

Write-Host '== 專案資料夾 =='
Set-Location $parent   # 不能站在要刪的資料夾裡
Remove-Item -Recurse -Force $repo
Remove-Item -Force -ErrorAction SilentlyContinue "$parent\smartlock_home.tgz", "$parent\README-windows.md", "$parent\操作步驟.md", "$parent\操作步驟.pdf", "$parent\一鍵移除.bat", "$parent\一鍵Demo.bat"
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "$parent\期末成果發表"
if (-not (Get-ChildItem -Force $parent)) { Set-Location (Split-Path $parent); Remove-Item -Force $parent; Write-Host "已刪空資料夾 $parent" }
if (Test-Path $repo) { Write-Warning "$repo 沒刪乾淨（可能有檔案被其他程式開著），關掉後手動刪" } else { Write-Host "已刪 $repo" }

Write-Host ''
Write-Host '完成。USB 隨身碟或下載資料夾裡如果還有 5g-door-win.zip / smartlock_home.tgz（含人臉特徵），也請一起刪掉。'
