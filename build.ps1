<#
.SYNOPSIS
Build the portable Windows app. Distribute the entire bin folder.
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
.EXAMPLE
.\build.ps1 -Python "C:\Python313\python.exe" -FFmpegDir "D:\Tools\ffmpeg\bin"
#>
[CmdletBinding()]
param(
    [string]$Python,
    [string]$FFmpegDir
)

$ErrorActionPreference = 'Stop'

function Find-MediaTool([string]$Name) {
    if ($FFmpegDir) {
        return (Get-Item -LiteralPath (Join-Path $FFmpegDir $Name)).FullName
    }
    $command = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue
    if (!$command) {
        throw "Cannot find $Name. Add FFmpeg to PATH or pass -FFmpegDir pointing to the folder containing both executables."
    }
    return $command.Source
}

$ffmpeg = Find-MediaTool 'ffmpeg.exe'
$ffprobe = Find-MediaTool 'ffprobe.exe'
if ($Python) {
    $Python = (Get-Command $Python -CommandType Application).Source
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $venv = 'build\venv\Scripts\python.exe'
    if ($Python -or !(Test-Path -LiteralPath $venv)) {
        if ($Python) {
            & $Python -m venv build\venv
        } elseif (Get-Command py.exe -ErrorAction SilentlyContinue) {
            py.exe -3 -m venv build\venv
        } else {
            python.exe -m venv build\venv
        }
        if ($LASTEXITCODE) { throw 'Could not create the build environment. Specify a Python 3 installation with -Python.' }
    }

    & $venv -m pip install --disable-pip-version-check -q -r requirements.txt 'PyInstaller>=6.11,<7'
    if ($LASTEXITCODE) { throw 'Installing build dependencies failed.' }
    & $venv -c 'import tkinter, PIL, mido, sounddevice, OpenGL.Tk'
    if ($LASTEXITCODE) { throw 'The build environment is missing a required module.' }

    Write-Host "Using $ffmpeg and $ffprobe"
    $stage = New-Item -ItemType Directory -Path "build\package-$([guid]::NewGuid())"
    foreach ($tool in @($ffmpeg, $ffprobe)) {
        Copy-Item -LiteralPath $tool -Destination $stage.FullName
        # Shared FFmpeg releases ship versioned library DLLs beside the tools.
        Get-ChildItem -LiteralPath (Split-Path $tool) -Filter '*.dll' -File |
            Where-Object { $_.Name -match '^(avcodec|avdevice|avfilter|avformat|avutil|postproc|swresample|swscale)-\d+\.dll$' } |
            Copy-Item -Destination $stage.FullName
    }

    # Check the actual copied binaries and the preview codec without the developer's PATH.
    $originalPath = $env:PATH
    Push-Location -LiteralPath $stage.FullName
    try {
        $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
        & .\ffmpeg.exe -nostdin -v error -f lavfi -i anullsrc -t 0.1 -c:a libvorbis check.ogg
        if ($LASTEXITCODE) { throw 'The packaged FFmpeg could not encode Vorbis. Try a static full build with -FFmpegDir.' }
        & .\ffprobe.exe -v error -show_entries format=duration check.ogg | Out-Null
        if ($LASTEXITCODE) { throw 'The packaged ffprobe failed. Try a static full build with -FFmpegDir.' }
        Remove-Item -LiteralPath check.ogg
    } finally {
        $env:PATH = $originalPath
        Pop-Location
    }

    $icon = Join-Path $PSScriptRoot 'assets\icon.png'
    # PyOpenGL looks up WGL extensions dynamically when the preview opens.
    & $venv -m PyInstaller --noconfirm --windowed --onefile --noupx --name mid2rlrr @(
        '--specpath', 'build', '--workpath', 'build\pyinstaller', '--distpath', 'build\dist',
        '--icon', $icon, '--add-data', "${icon}:assets",
        '--hidden-import', 'OpenGL.Tk.win32', '--collect-submodules', 'OpenGL.WGL', 'main.py'
    )
    if ($LASTEXITCODE) { throw 'PyInstaller failed to build mid2rlrr.exe.' }

    # Moving the PyInstaller output directly can carry an open write handle into bin.
    Copy-Item -LiteralPath 'build\dist\mid2rlrr.exe' -Destination $stage.FullName
    $bin = New-Item -ItemType Directory -Path 'bin' -Force
    Get-ChildItem -LiteralPath $stage.FullName -File | Move-Item -Destination $bin.FullName -Force
    Remove-Item -LiteralPath $stage.FullName

    # A writer can block both Explorer's icon lookup and Windows startup.
    $app = Join-Path $bin.FullName 'mid2rlrr.exe'
    try {
        [System.IO.File]::Open($app, 'Open', 'Read', 'Read').Dispose()
    } catch [System.IO.IOException] {
        throw "Cannot open the published executable for reading: $app. $($_.Exception.Message)"
    }
    Write-Host "Ready to distribute: $($bin.FullName)"
} finally {
    Pop-Location
}
