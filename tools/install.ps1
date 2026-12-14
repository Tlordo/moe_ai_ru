# -*- coding: utf-8 -*-
# Установщик зависимостей «Моё-АИ (RU)».
#
# Скачивает в папку программы (ничего не ставит в систему):
#   python\       — портативный Python 3.12 (официальный embed-архив с python.org)
#   lib\          — пакеты Python из PyPI (PySide6, requests, vosk, sounddevice, numpy)
#   tools\llama\  — движок llama.cpp (последний релиз ggml-org/llama.cpp для Windows)
#   tools\sing-box\ — VPN-клиент sing-box (последний релиз SagerNet/sing-box для Windows)
#
# Запуск: install.cmd  (или: powershell -ExecutionPolicy Bypass -File tools\install.ps1)
# Повторный запуск безопасен: уже установленное и рабочее не перекачивается.
# Ключи: -Force — переустановить всё; -SkipLlama — не трогать tools\llama.

param(
    [switch]$Force,
    [switch]$SkipLlama
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # иначе Invoke-WebRequest очень медленный
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = "3.12.10"
$AppDir = Split-Path -Parent $PSScriptRoot
$PyDir = Join-Path $AppDir "python"
$PyExe = Join-Path $PyDir "python.exe"
$LibDir = Join-Path $AppDir "lib"
$LlamaDir = Join-Path $AppDir "tools\llama"
$SingBoxDir = Join-Path $AppDir "tools\sing-box"
$Req = Join-Path $AppDir "requirements.txt"
$TmpDir = Join-Path $AppDir "data\tmp\install"

function Write-Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Ok($text) { Write-Host "    $text" -ForegroundColor Green }
function Write-Warn2($text) { Write-Host "    $text" -ForegroundColor Yellow }

function Get-File($url, $dest) {
    Write-Host "    скачиваю $url"
    for ($i = 1; $i -le 3; $i++) {
        try {
            Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing -Headers @{ "User-Agent" = "moe-ai-ru-installer" }
            return
        } catch {
            if ($i -eq 3) { throw }
            Write-Warn2 "ошибка загрузки, повтор ($i/3)..."
            Start-Sleep -Seconds 2
        }
    }
}

# Запуск внешней программы: stderr не считается ошибкой (PowerShell 5.1),
# результат проверяется по коду возврата.
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [switch]$Quiet)
    $ErrorActionPreference = "Continue"
    if ($Quiet) { & $Exe @Arguments *> $null } else { & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host "    $_" } }
    return $LASTEXITCODE
}

function Test-Python {
    if (-not (Test-Path $PyExe)) { return $false }
    return ((Invoke-Native $PyExe @("-c", "import socket, ssl, sqlite3, ctypes, winsound, decimal") -Quiet) -eq 0)
}

function Test-Lib {
    if (-not (Test-Path $LibDir)) { return $false }
    $code = "import sys; sys.path.insert(0, r'$LibDir'); " +
            "import PySide6.QtWidgets, PySide6.QtWebEngineWidgets, PySide6.QtMultimedia, requests, vosk, sounddevice, numpy"
    return ((Invoke-Native $PyExe @("-c", $code) -Quiet) -eq 0)
}

function Test-Llama {
    $exe = Join-Path $LlamaDir "llama-server.exe"
    if (-not (Test-Path $exe)) { return $false }
    return ((Invoke-Native $exe @("--version") -Quiet) -eq 0)
}

New-Item -ItemType Directory -Force $TmpDir | Out-Null

# --- 1. Python ---------------------------------------------------------------
Write-Step "Портативный Python $PythonVersion"
if (-not $Force -and (Test-Python)) {
    Write-Ok "уже установлен"
} else {
    $zip = Join-Path $TmpDir "python-embed.zip"
    Get-File "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" $zip
    if (Test-Path $PyDir) { Remove-Item -Recurse -Force $PyDir }
    Expand-Archive -Path $zip -DestinationPath $PyDir -Force
    # включаем site-packages (нужно для pip)
    $pth = Get-ChildItem $PyDir -Filter "python3*._pth" | Select-Object -First 1
    (Get-Content $pth.FullName) -replace "^#\s*import site", "import site" | Set-Content -Encoding ascii $pth.FullName
    if (-not (Test-Python)) { throw "Python установлен, но не запускается." }
    Write-Ok "готово"
}

# --- 2. pip --------------------------------------------------------------------
Write-Step "pip"
if ((Invoke-Native $PyExe @("-m", "pip", "--version") -Quiet) -ne 0) {
    $getpip = Join-Path $TmpDir "get-pip.py"
    Get-File "https://bootstrap.pypa.io/get-pip.py" $getpip
    $rc = Invoke-Native $PyExe @($getpip, "--no-warn-script-location")
    if ($rc -ne 0) { throw "Не удалось установить pip." }
}
# setuptools/wheel нужны для пакетов, которые ставятся из исходников (srt для vosk).
# Изоляция сборки во встроенном Python не работает (._pth игнорирует PYTHONPATH),
# поэтому сборочные инструменты ставим прямо в него и собираем без изоляции.
if ((Invoke-Native $PyExe @("-c", "import setuptools, wheel") -Quiet) -ne 0) {
    $rc = Invoke-Native $PyExe @("-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check", "setuptools", "wheel")
    if ($rc -ne 0) { throw "Не удалось установить setuptools." }
}
Write-Ok "готово"

# --- 3. Пакеты -----------------------------------------------------------------
Write-Step "Пакеты Python (PySide6, requests, vosk, sounddevice, numpy) -> lib\"
if (-not $Force -and (Test-Lib)) {
    Write-Ok "уже установлены"
} else {
    # Старую папку сначала переименовываем: если Мона запущена и держит файлы,
    # переименование не пройдёт и мы ничего не испортим.
    $OldLib = "$LibDir.old"
    if (Test-Path $OldLib) { Remove-Item -Recurse -Force $OldLib -ErrorAction SilentlyContinue }
    if (Test-Path $LibDir) {
        try { Rename-Item -LiteralPath $LibDir -NewName (Split-Path $OldLib -Leaf) -ErrorAction Stop }
        catch { throw "Папка lib занята: закройте Мону (значок в трее → Выход) и запустите установку снова." }
    }
    $env:PIP_CACHE_DIR = Join-Path $AppDir "data\cache\pip"
    $rc = Invoke-Native $PyExe @("-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check", "--no-build-isolation", "--target", $LibDir, "-r", $Req)
    if ($rc -ne 0) { throw "pip не смог установить пакеты." }
    if (-not (Test-Lib)) { throw "Пакеты установлены, но не импортируются." }
    Remove-Item -Recurse -Force $OldLib -ErrorAction SilentlyContinue
    Write-Ok "готово"
}

# --- 4. llama.cpp -------------------------------------------------------------
if ($SkipLlama) {
    Write-Step "llama.cpp пропущен (-SkipLlama)"
} else {
    Write-Step "Движок llama.cpp -> tools\llama\"
    if (-not $Force -and (Test-Llama)) {
        Write-Ok "уже установлен"
    } else {
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers @{ "User-Agent" = "moe-ai-ru-installer" }
        $asset = $rel.assets | Where-Object { $_.name -match "bin-win-cpu-x64\.zip$" } | Select-Object -First 1
        if (-not $asset) { throw "В релизе llama.cpp $($rel.tag_name) нет сборки win-cpu-x64." }
        $zip = Join-Path $TmpDir $asset.name
        Get-File $asset.browser_download_url $zip
        $unz = Join-Path $TmpDir "llama"
        if (Test-Path $unz) { Remove-Item -Recurse -Force $unz }
        Expand-Archive -Path $zip -DestinationPath $unz -Force
        $server = Get-ChildItem $unz -Recurse -Filter "llama-server.exe" | Select-Object -First 1
        if (-not $server) { throw "В архиве llama.cpp нет llama-server.exe." }
        if (Test-Path $LlamaDir) { Remove-Item -Recurse -Force $LlamaDir }
        New-Item -ItemType Directory -Force $LlamaDir | Out-Null
        $src = $server.DirectoryName
        Copy-Item (Join-Path $src "llama-server.exe") $LlamaDir
        Get-ChildItem $src -Filter "*.dll" | Copy-Item -Destination $LlamaDir
        Get-ChildItem $src -Filter "LICENSE*" | Copy-Item -Destination $LlamaDir
        if (-not (Test-Llama)) { throw "llama-server.exe не запускается." }
        Write-Ok "готово ($($rel.tag_name))"
    }
}

# --- 5. sing-box (VPN) ---------------------------------------------------------
Write-Step "VPN-клиент sing-box -> tools\sing-box\"
$sbExe = Join-Path $SingBoxDir "sing-box.exe"
if (-not $Force -and (Test-Path $sbExe) -and ((Invoke-Native $sbExe @("version") -Quiet) -eq 0)) {
    Write-Ok "уже установлен"
} else {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/SagerNet/sing-box/releases/latest" -Headers @{ "User-Agent" = "moe-ai-ru-installer" }
    $asset = $rel.assets | Where-Object { $_.name -match "^sing-box-[\d.]+-windows-amd64\.zip$" } | Select-Object -First 1
    if (-not $asset) { throw "В релизе sing-box $($rel.tag_name) нет сборки windows-amd64." }
    $zip = Join-Path $TmpDir $asset.name
    Get-File $asset.browser_download_url $zip
    $unz = Join-Path $TmpDir "sing-box"
    if (Test-Path $unz) { Remove-Item -Recurse -Force $unz }
    Expand-Archive -Path $zip -DestinationPath $unz -Force
    $found = Get-ChildItem $unz -Recurse -Filter "sing-box.exe" | Select-Object -First 1
    if (-not $found) { throw "В архиве sing-box нет sing-box.exe." }
    if (Test-Path $SingBoxDir) { Remove-Item -Recurse -Force $SingBoxDir }
    New-Item -ItemType Directory -Force $SingBoxDir | Out-Null
    Get-ChildItem $found.DirectoryName | Copy-Item -Destination $SingBoxDir
    if ((Invoke-Native $sbExe @("version") -Quiet) -ne 0) { throw "sing-box.exe не запускается." }
    Write-Ok "готово ($($rel.tag_name))"
}

Remove-Item -Recurse -Force $TmpDir -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "Установка завершена. Запускайте run.cmd" -ForegroundColor Green
