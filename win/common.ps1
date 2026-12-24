# start.ps1、enroll.ps1、demo.ps1 共用（用 . $PSScriptRoot\common.ps1 載入；呼叫前要有 $Name）
$repo = (Resolve-Path "$PSScriptRoot\..").Path
$camPid = Join-Path $env:TEMP 'door-cam.pid'

function VM([string]$cmd) {
  multipass exec $Name -- bash -lc $cmd
  if ($LASTEXITCODE -ne 0) { throw "VM 指令失敗：$cmd" }
}

function Get-Eth1 {
  $ip = (multipass exec $Name -- bash -lc 'ip -4 -o addr show dev eth1 | awk ''{print $4}'' | cut -d/ -f1').Trim()
  if (-not $ip) { throw 'eth1 沒有 IP：VM 沒接上區網，見 docs/setup-windows.md' }
  $ip
}

function Stop-Cam {
  if (Test-Path $camPid) { Stop-Process -Id (Get-Content $camPid) -ErrorAction SilentlyContinue; Remove-Item $camPid }
}

# Hyper-V 的 VM 讀不到筆電鏡頭：Windows 上開 cam_server（只給 VM 的 $ip 拿），回傳 Windows 這邊的 IP
function Start-Cam([string]$ip) {
  $py = Join-Path $repo '.venv\Scripts\python.exe'
  if (-not (Test-Path $py)) {
    Write-Host '第一次用筆電鏡頭：建 Windows 的 Python 環境（約 1 分鐘）'
    py -m venv (Join-Path $repo '.venv') | Out-Host   # 函式的輸出就是回傳值，安裝訊息要直接印出來
    if ($LASTEXITCODE -ne 0) { throw '建不了 Python 環境：先安裝 Python 3（python.org，勾 Add to PATH）' }
    & $py -m pip install -q opencv-python==4.11.0.86 numpy | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'pip 安裝 opencv-python 失敗' }
  }
  Stop-Cam
  $win = (Find-NetRoute -RemoteIPAddress $ip | Select-Object -First 1).IPAddress   # Windows 這邊和 VM 同網段的位址
  $log = Join-Path $env:TEMP 'door-cam.log'
  $p = Start-Process $py -ArgumentList "`"$repo\win\cam_server.py`" --allow $ip" -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $log -RedirectStandardError "$log.err"
  $p.Id | Set-Content $camPid
  Start-Sleep 5
  if ($p.HasExited) { Get-Content "$log.err" -Tail 5; throw '筆電鏡頭打不開：設定 → 隱私權 → 相機，允許桌面應用程式使用相機' }
  Write-Host "[ OK ] 筆電鏡頭（$win`:8554，只給 VM 拿）"
  $win
}
