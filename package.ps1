# Package ProtoForge MVP into a clean deliverable ZIP archive (ready for Docker or standalone deployment)
param([switch]$SkipFrontendBuild)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistDir = Join-Path $Root "dist_package"
$StageDir = Join-Path $DistDir "protoforge-mvp"
$ZipPath = Join-Path $DistDir "protoforge-mvp-bundle.zip"

if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null

# Ensure frontend dist is freshly built
if (-not $SkipFrontendBuild) {
    Push-Location "$Root\frontend"
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed (exit $LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path "$Root\frontend\dist\index.html" -PathType Leaf)) {
    throw "Missing frontend/dist/index.html"
}

# Copy root deployment files
foreach ($f in @("Dockerfile", "docker-compose.yml", ".env.example", ".env.dev.example", ".env.prod.example", "README.md")) {
    $src = Join-Path $Root $f
    if (Test-Path $src) { Copy-Item $src (Join-Path $StageDir $f) }
}

foreach ($dir in @("plugins", "deploy")) {
    Copy-Item -Recurse "$Root\$dir" $StageDir
}

# Skip local data before copying, including nested caches.
function Copy-SourceDirectory([string]$Source, [string]$Destination) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    foreach ($entry in Get-ChildItem -LiteralPath $Source -Force) {
        if ($entry.PSIsContainer) {
            if ($entry.Name -in @("node_modules", ".venv", "__pycache__", "local_ssd_data", "nas_storage", ".pytest_runtime", ".pytest_cache")) { continue }
            Copy-SourceDirectory $entry.FullName (Join-Path $Destination $entry.Name)
        } else {
            Copy-Item -LiteralPath $entry.FullName -Destination $Destination
        }
    }
}

Copy-SourceDirectory "$Root\.claude\skills" "$StageDir\.claude\skills"

New-Item -ItemType Directory -Path "$StageDir\backend" -Force | Out-Null
foreach ($file in @("pyproject.toml", "uv.lock", "requirements.txt")) {
    Copy-Item "$Root\backend\$file" "$StageDir\backend"
}
foreach ($dir in @("app", "scripts", "tests", "mastergo-adapter")) {
    Copy-SourceDirectory "$Root\backend\$dir" "$StageDir\backend\$dir"
}

# Copy frontend source + prebuilt dist (excluding node_modules)
New-Item -ItemType Directory -Path "$StageDir\frontend" -Force | Out-Null
foreach ($item in @("package.json", "package-lock.json", "tsconfig.json", "vite.config.ts", "eslint.config.js", "index.html", "src", "tests", "dist")) {
    $src = Join-Path "$Root\frontend" $item
    if (Test-Path $src) { Copy-Item -Recurse $src (Join-Path "$StageDir\frontend" $item) }
}

# Compress-Archive skips hidden directories such as .claude on Unix.
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($StageDir, $ZipPath)
Remove-Item -Recurse -Force $StageDir

$sizeMb = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Packaged deliverable created: $ZipPath ($sizeMb MB)" -ForegroundColor Green
