# Studio CLI Windows One-Click Installer
# Usage: .\install.ps1

$ErrorActionPreference = "Stop"
Write-Host "Installing Studio CLI..." -ForegroundColor Cyan

# 1. Verify Python
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.10+ not found in PATH. Please install Python first."
}

# 2. Install package in editable/standard mode (registers global `studio` and `studio-mcp`)
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
python -m pip install --upgrade pip
python -m pip install $repoRoot

# 3. Verify installation
Write-Host ""
Write-Host "Installed successfully!" -ForegroundColor Green
Write-Host "  1) First-time login:  studio login"
Write-Host "  2) Interactive CLI:   studio"
Write-Host "  3) One-shot call:     studio ask `"Hello`" -m neon"
Write-Host "  4) MCP server:        studio-mcp"
