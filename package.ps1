# Package ProtoForge MVP into a clean deliverable ZIP archive (ready for Docker or standalone deployment)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistDir = Join-Path $Root "dist_package"
$StageDir = Join-Path $DistDir "protoforge-mvp"
$ZipPath = Join-Path $DistDir "protoforge-mvp-bundle.zip"

if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null

# Ensure frontend dist is freshly built
if (-not (Test-Path "$Root\frontend\dist\index.html")) {
    Push-Location "$Root\frontend"
    npm run build
    Pop-Location
}

# Copy root deployment files
foreach ($f in @("Dockerfile", "docker-compose.yml", ".env.example", "start.ps1", "start.sh", "README.md", "Phase1_US定稿_Frozen.md")) {
    $src = Join-Path $Root $f
    if (Test-Path $src) { Copy-Item $src (Join-Path $StageDir $f) }
}

# Copy backend source (excluding .venv, __pycache__, local data)
New-Item -ItemType Directory -Path "$StageDir\backend" -Force | Out-Null
Copy-Item "$Root\backend\requirements.txt" "$StageDir\backend\requirements.txt"
Copy-Item -Recurse "$Root\backend\app" "$StageDir\backend\app"
if (Test-Path "$Root\backend\tests") { Copy-Item -Recurse "$Root\backend\tests" "$StageDir\backend\tests" }
Get-ChildItem -Path "$StageDir\backend" -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

# Copy frontend source + prebuilt dist (excluding node_modules)
New-Item -ItemType Directory -Path "$StageDir\frontend" -Force | Out-Null
foreach ($item in @("package.json", "package-lock.json", "tsconfig.json", "vite.config.ts", "index.html", "src", "dist")) {
    $src = Join-Path "$Root\frontend" $item
    if (Test-Path $src) { Copy-Item -Recurse $src (Join-Path "$StageDir\frontend" $item) }
}

Compress-Archive -Path "$StageDir\*" -DestinationPath $ZipPath -CompressionLevel Optimal
Remove-Item -Recurse -Force $StageDir

$sizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Packaged deliverable created: $ZipPath ($sizeMb MB)" -ForegroundColor Green
