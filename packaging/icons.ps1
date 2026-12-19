# Kemas logo PNG yang sama ke ukuran ikon Windows dan web.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$root = Split-Path -Parent $PSScriptRoot
$web = Join-Path $root 'mobile-web\dist'
$png = Join-Path $root 'desktop\app\assets\logo.png'
$original = [Drawing.Bitmap]::FromFile($png)
function Get-PahalaIconBytes([int]$size) {
    $bitmap = [Drawing.Bitmap]::new($size,$size,[Drawing.Imaging.PixelFormat]::Format32bppPArgb)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    $stream = [IO.MemoryStream]::new()
    try {
        $graphics.CompositingMode = [Drawing.Drawing2D.CompositingMode]::SourceCopy
        $graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $graphics.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::Half
        $graphics.DrawImage($original,[Drawing.Rectangle]::new(0,0,$size,$size))
        $bitmap.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
        return ,$stream.ToArray()
    } finally {
        $graphics.Dispose()
        $bitmap.Dispose()
        $stream.Dispose()
    }
}
try {
    if ($original.Width -ne $original.Height) {throw 'Logo harus persegi.'}
    $sizes = @(16,20,24,32,40,48,64,96,128,256)
    $output = [IO.MemoryStream]::new()
    $writer = [IO.BinaryWriter]::new($output)
    $writer.Write([UInt16]0)
    $writer.Write([UInt16]1)
    $writer.Write([UInt16]$sizes.Count)
    $offset = 6 + 16*$sizes.Count
    $images = @{}
    foreach($size in $sizes) {
        $bytes = Get-PahalaIconBytes $size
        $images[$size] = $bytes
        $writer.Write([byte]($size % 256))
        $writer.Write([byte]($size % 256))
        $writer.Write([UInt16]0)
        $writer.Write([UInt16]1)
        $writer.Write([UInt16]32)
        $writer.Write([int]$bytes.Length)
        $writer.Write([int]$offset)
        $offset += $bytes.Length
    }
    foreach($size in $sizes) { $writer.Write([byte[]]$images[$size]) }
    $writer.Flush()
    [IO.File]::WriteAllBytes((Join-Path $PSScriptRoot 'apotek-pahala.ico'),$output.ToArray())
    $writer.Dispose()
    $output.Dispose()
    foreach($size in @(192,512)) {
        [IO.File]::WriteAllBytes((Join-Path $web "icon-$size.png"),(Get-PahalaIconBytes $size))
    }
    [IO.File]::WriteAllBytes((Join-Path $web 'apple-touch-icon.png'),(Get-PahalaIconBytes 180))
    $encoded = [Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $web 'icon-512.png')))
    $svg = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 512 512" role="img" aria-label="Apotek Pahala"><image width="512" height="512" xlink:href="data:image/png;base64,'+$encoded+'"/></svg>'
    [IO.File]::WriteAllText((Join-Path $web 'logo.svg'),$svg)
} finally {
    $original.Dispose()
}
