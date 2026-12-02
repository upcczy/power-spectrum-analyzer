$ErrorActionPreference = 'Stop'
$applicationRoot = $PSScriptRoot
$applicationPython = Join-Path $applicationRoot '.venv\Scripts\python.exe'
$apsOriginalBuildPath = $env:PATH
$apsOriginalPythonPath = $env:PYTHONPATH
if (-not (Test-Path -LiteralPath $applicationPython)) {
    throw '未找到 .venv 环境。请先创建 Python 3.12 虚拟环境并安装 requirements-dev.txt。'
}
Push-Location -LiteralPath $applicationRoot
try {
    $apsBasePython = (& $applicationPython -c 'import sys; print(sys.base_prefix)').Trim()
    $env:PATH = (@((Join-Path $apsBasePython 'DLLs'), $apsBasePython,
        (Join-Path $applicationRoot '.venv\Lib\site-packages\PySide6'),
        (Join-Path $applicationRoot '.venv\Scripts'),
        (Join-Path $env:SystemRoot 'System32'), $env:SystemRoot) -join ';')
    $env:PYTHONPATH = ''
    & $applicationPython scripts/prepare_release.py
    if ($LASTEXITCODE -ne 0) { throw 'Icon preparation failed.' }
    & $applicationPython -m PyInstaller --noconfirm --clean windows.spec
    if ($LASTEXITCODE -ne 0) { throw 'Windows 程序打包失败。' }
    Copy-Item -LiteralPath (Join-Path $applicationRoot 'README.md') -Destination (Join-Path $applicationRoot 'dist\PowerSpectrumAnalyzer\使用说明.md') -Force
    foreach ($apsReleaseDocument in @('IMPLEMENTATION_NOTES.md', 'requirements-lock.txt')) {
        Copy-Item -LiteralPath (Join-Path $applicationRoot $apsReleaseDocument) -Destination (Join-Path $applicationRoot 'dist\PowerSpectrumAnalyzer') -Force
    }
    & $applicationPython scripts/prepare_release.py --notices
    if ($LASTEXITCODE -ne 0) { throw 'License collection failed.' }
    Write-Output (Join-Path $applicationRoot 'dist\PowerSpectrumAnalyzer\PowerSpectrumAnalyzer.exe')
}
finally {
    $env:PATH = $apsOriginalBuildPath
    $env:PYTHONPATH = $apsOriginalPythonPath
    Pop-Location
}
