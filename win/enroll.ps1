# 新增住戶（Windows）：用筆電鏡頭拍 30 張，寫進 VM 裡的門禁資料庫。現有住戶不動；名字已存在就補拍（加上新的照片特徵）。
# 用法（PowerShell，在專案資料夾）：
#   powershell -ExecutionPolicy Bypass -File win\enroll.ps1 -Person alice              # 能開門
#   powershell -ExecutionPolicy Bypass -File win\enroll.ps1 -Person bob -Role guest    # 認得但不開門
# 名字只能用英文、數字、減號。登錄完重跑 start.ps1，邊緣伺服器才會讀到新住戶。
param(
  [Parameter(Mandatory = $true)][string]$Person,
  [ValidateSet('master', 'guest')][string]$Role = 'master',
  [string]$Name = 'core5g'
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
if ($Person -notmatch '^[A-Za-z0-9-]+$') { throw '名字只能用英文、數字、減號' }

multipass start $Name
$ip = Get-Eth1
$win = Start-Cam $ip
VM "cd ~/5g-door-access && SMARTLOCK_HOME=~/smartlock_home ~/smartlock_home/.venv/bin/python -m doorlink.enroll $Person --role $Role --source url:http://${win}:8554/"
Write-Host ''
Write-Host '下一步：重跑 start.ps1（-Local 或 -Pi ...），邊緣伺服器才會讀到新住戶'
