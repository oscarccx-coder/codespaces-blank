# Defaults to the current user's Desktop. An explicit directory supports isolated tests.
# Called after explicit confirmation in Setup/01_INSTALL_APOLLO.bat.
param([string]$DesktopPath = "")
$ErrorActionPreference = "Stop"
$folder = Split-Path -Parent $MyInvocation.MyCommand.Path
$base = (Resolve-Path (Join-Path $folder "..")).Path
$desktop = if ($DesktopPath) { $DesktopPath } else { [Environment]::GetFolderPath("Desktop") }
if (!(Test-Path -LiteralPath $desktop -PathType Container)) { throw "Shortcut output directory does not exist." }
$shell = New-Object -ComObject WScript.Shell
$pythonw = Join-Path $base ".venv\Scripts\pythonw.exe"
$launcher = Join-Path $base "launch_apollo.pyw"
if (!(Test-Path $pythonw) -or !(Test-Path $launcher)) {
    throw "Apollo's private Python environment or launcher is missing. Run 01_INSTALL_APOLLO.bat."
}
foreach ($item in @(
    @{Name="Apollo.lnk"; Target=$pythonw; Arguments=('-E "'+$launcher+'"'); Info="Start Apollo"},
    @{Name="Apollo Setup.lnk"; Target=(Join-Path $folder "10_SETUP_WIZARD.bat"); Arguments=""; Info="Apollo Setup & Recovery"}
)) {
    $link = $shell.CreateShortcut((Join-Path $desktop $item.Name))
    $link.TargetPath = $item.Target
    $link.Arguments = $item.Arguments
    $link.WorkingDirectory = $base
    $link.Description = $item.Info
    $icon = Join-Path $base "apollo_logo.ico"
    if (Test-Path $icon) { $link.IconLocation = $icon }
    $link.Save()
}
Write-Output "Apollo desktop shortcuts created for the current user."
