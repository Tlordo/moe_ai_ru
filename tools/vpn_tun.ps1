# Запускается от имени администратора (Windows спрашивает разрешение).
# Держит sing-box в режиме «весь компьютер» (TUN) и останавливает его, когда
# Мона просит (файл-флаг StopFile) или когда сама Мона закрылась.
param(
    [Parameter(Mandatory)] [string] $SingBox,
    [Parameter(Mandatory)] [string] $Config,
    [Parameter(Mandatory)] [string] $WorkDir,
    [Parameter(Mandatory)] [int]    $ParentPid,
    [Parameter(Mandatory)] [string] $StopFile,
    [Parameter(Mandatory)] [string] $Marker
)
$ErrorActionPreference = "Stop"
Remove-Item -LiteralPath $StopFile -ErrorAction SilentlyContinue
Set-Content -LiteralPath $Marker -Value $PID -Encoding ascii
try {
    $p = Start-Process -FilePath $SingBox -ArgumentList @("run", "-c", "`"$Config`"", "-D", "`"$WorkDir`"") `
        -WindowStyle Hidden -PassThru
    while (-not $p.HasExited) {
        if (Test-Path -LiteralPath $StopFile) { break }
        if (-not (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 400
    }
    if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
}
finally {
    Remove-Item -LiteralPath $Marker -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $StopFile -ErrorAction SilentlyContinue
}
