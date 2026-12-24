# 큰돈 추적: 내 컴퓨터(Windows)에서 자료를 새로 받고 알림을 보낸다.
# GitHub 자동 실행을 켰다면 이 파일은 쓰지 않는다. 둘 다 켜면 같은 소식이 두 번 올 수 있다.
# 연락처와 텔레그램 값은 contract-tracker\.env 에 적는다(.env.example 참고).
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONPATH = Join-Path $root "src"
$env:PYTHONUTF8 = "1"
$python = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }
& $python -m c2r bigmoney-update
$code = $LASTEXITCODE
& $python -m c2r jump-update
if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
& $python -m c2r bigmoney-send
if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
# 3은 일부 회사만 실패한 것이고 알림에 이미 들어 있다
if ($code -ne 0 -and $code -ne 3) { & $python -m c2r notify failed }
exit $code
