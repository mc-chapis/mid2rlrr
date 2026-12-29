<#
.SYNOPSIS
Build the portable Windows app and bin\mid2rlrr.7z with Python and 7-Zip.
.DESCRIPTION
Downloads a pinned FFmpeg Essentials release into build\downloads on first use.
Use -FFmpegDir for a local build instead, or -SevenZip for a custom 7z.exe path.
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
.EXAMPLE
.\build.ps1 -Python "C:\Python313\python.exe" -FFmpegDir "D:\Tools\ffmpeg\bin"
#>
[CmdletBinding()]
param(
    [string]$Python,
    [string]$FFmpegDir,
    [string]$SevenZip
)

$ErrorActionPreference = 'Stop'

function Find-SevenZip {
    $command = Get-Command 7z.exe, 7zz.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($command) { return $command.Source }
    foreach ($root in @($env:ProgramFiles, $env:ProgramW6432, ${env:ProgramFiles(x86)})) {
        if (!$root) { continue }
        $path = Join-Path $root '7-Zip\7z.exe'
        if (Test-Path -LiteralPath $path -PathType Leaf) { return $path }
    }
    throw 'Install 7-Zip or pass -SevenZip with the path to 7z.exe.'
}

function Install-FFmpegEssentials([string]$Destination) {
    # Pin the release and its GitHub asset digest together. With 9.1, short
    # two-track previews intermittently lost their padding to 30 seconds.
    $version = '8.1.2'
    $sha256 = 'e25b682664025d49034c981afb4bae36238a40f29a3cc1c713ad9a8b5b3528f6'
    $package = "ffmpeg-$version-essentials_build"
    $cache = New-Item -ItemType Directory -Path 'build\downloads' -Force
    $archive = Join-Path $cache.FullName "$package.7z"
    if (!(Test-Path -LiteralPath $archive) -or (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $sha256) {
        Write-Host "Downloading FFmpeg Essentials $version..."
        $ProgressPreference = 'SilentlyContinue'
        $partial = "$archive.part"
        try {
            $url = "https://github.com/GyanD/codexffmpeg/releases/download/$version/$package.7z"
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $partial
            if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $sha256) {
                throw 'FFmpeg Essentials checksum mismatch. Refusing to extract the download.'
            }
            Move-Item -LiteralPath $partial -Destination $archive -Force
        } finally {
            if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial }
        }
    }
    Write-Host "Using verified FFmpeg Essentials $version"
    & $SevenZip e -y "-o$Destination" $archive @(
        "$package\bin\ffmpeg.exe", "$package\bin\ffprobe.exe"
    )
    if ($LASTEXITCODE) { throw 'Could not extract FFmpeg Essentials.' }
}

if (!$SevenZip) { $SevenZip = Find-SevenZip }
$SevenZip = (Get-Command $SevenZip -CommandType Application).Source
if ($FFmpegDir) { $FFmpegDir = (Get-Item -LiteralPath $FFmpegDir).FullName }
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

    $stage = New-Item -ItemType Directory -Path "build\package-$([guid]::NewGuid())"
    if ($FFmpegDir) {
        Write-Host "Using local tools from $FFmpegDir"
        foreach ($tool in 'ffmpeg.exe', 'ffprobe.exe') {
            Copy-Item -LiteralPath (Join-Path $FFmpegDir $tool) -Destination $stage.FullName
        }
        # Shared FFmpeg releases ship versioned library DLLs beside the tools.
        Get-ChildItem -LiteralPath $FFmpegDir -Filter '*.dll' -File |
            Where-Object { $_.Name -match '^(avcodec|avdevice|avfilter|avformat|avutil|postproc|swresample|swscale)-\d+\.dll$' } |
            Copy-Item -Destination $stage.FullName
    } else {
        Install-FFmpegEssentials $stage.FullName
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
    # Compress a fresh staging directory so stale files and archives in bin stay out.
    # The dictionary spans both tools, which share most of their compiled code.
    Push-Location -LiteralPath $stage.FullName
    try {
        $files = (Get-ChildItem -File).Name
        & $SevenZip a -t7z -mx=9 -md=192m -mmt=2 -ms=on -mf=BCJ2 mid2rlrr.7z @files
        if ($LASTEXITCODE) { throw 'Creating mid2rlrr.7z failed.' }
        & $SevenZip t mid2rlrr.7z
        if ($LASTEXITCODE) { throw 'Archive verification failed.' }
    } finally {
        Pop-Location
    }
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
    Write-Host "Ready to distribute: $($bin.FullName)\mid2rlrr.7z"
} finally {
    Pop-Location
}
