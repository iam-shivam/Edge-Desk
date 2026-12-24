$ErrorActionPreference='Stop'
$target=Join-Path $PSScriptRoot 'tools'
New-Item -ItemType Directory -Force -Path $target | Out-Null
$rel=Invoke-RestMethod 'https://api.github.com/repos/zerodha/kite-cli/releases/latest'
$tag=$rel.tag_name
if ($tag -notmatch '^v?[0-9.]+$'){throw "Unexpected release tag"}
$zip="kite-$($tag.TrimStart('v'))-x86_64-pc-windows-msvc.zip"
$base="https://github.com/zerodha/kite-cli/releases/download/$tag"
Write-Host "Verifying official Kite release $tag"
$file=Join-Path $target $zip
Invoke-WebRequest "$base/$zip" -OutFile $file
$lines=(Invoke-RestMethod "$base/checksums.txt") -split "`n"
$expected=($lines | Where-Object { $_.Trim().EndsWith($zip) }) -split '\s+' | Select-Object -First 1
if (!$expected -or (Get-FileHash $file -Algorithm SHA256).Hash -ne $expected) {throw 'Release checksum mismatch'}
Expand-Archive -LiteralPath $file -DestinationPath (Join-Path $target $tag) -Force
$exe=Get-ChildItem -LiteralPath (Join-Path $target $tag) -Filter kite.exe -Recurse | Select-Object -First 1
Copy-Item -LiteralPath $exe.FullName -Destination (Join-Path $target 'kite.exe') -Force
& (Join-Path $target 'kite.exe') --version
