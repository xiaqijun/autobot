# 实测 Windows 自带 OCR（Windows.Media.Ocr）在真实屏幕截图上的速度与效果
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms

# ---- WinRT 异步调用的 PowerShell 辅助 ----
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Storage.StorageFile, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]

# ---- 截屏 ----
$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
Write-Host "截图区域: $($bounds.Width)x$($bounds.Height)"

$sw = [Diagnostics.Stopwatch]::StartNew()
$bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($bounds.X, $bounds.Y, 0, 0, $bmp.Size)
$shot = Join-Path $env:TEMP "ocr_shot.png"
$bmp.Save($shot, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
$sw.Stop()
Write-Host ("截屏耗时: {0:N0} ms  (文件 {1:N0} KB)" -f $sw.Elapsed.TotalMilliseconds, ((Get-Item $shot).Length / 1KB))

# ---- OCR ----
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($shot)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$softwareBitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$lang = New-Object Windows.Globalization.Language "zh-Hans-CN"
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (-not $engine) { Write-Host "无法创建中文 OCR 引擎"; exit 1 }

# 预热一次
$null = Await ($engine.RecognizeAsync($softwareBitmap)) ([Windows.Media.Ocr.OcrResult])

foreach ($pass in 1..3) {
    $sw.Restart()
    $result = Await ($engine.RecognizeAsync($softwareBitmap)) ([Windows.Media.Ocr.OcrResult])
    $sw.Stop()
    Write-Host ("第 {0} 次识别: {1:N0} ms   行数 {2}   识别到 {3} 个词" -f $pass, $sw.Elapsed.TotalMilliseconds, $result.Lines.Count, $result.Text.Split(' ').Count)
}

Write-Host ""
Write-Host "=== 识别结果（前 25 行）==="
$out = New-Object System.Collections.Generic.List[string]
$out.Add("# Windows.Media.Ocr 实测结果")
$out.Add("")
$out.Add("截图: $($bounds.Width)x$($bounds.Height)   语言: zh-Hans-CN")
$out.Add("引擎支持的语言: " + (($langs | ForEach-Object { $_.LanguageTag }) -join ', '))
$out.Add("")
$out.Add("# [x,y] = 该行首个词的左上角坐标")
foreach ($line in $result.Lines) {
    $text = $line.Text
    $xy = ""
    try {
        $w0 = @($line.Words)[0]
        $br = $w0.BoundingRect
        $x = [int](@($br.X)[0])
        $y = [int](@($br.Y)[0])
        $xy = "[" + $x.ToString().PadLeft(4) + "," + $y.ToString().PadLeft(4) + "] "
    } catch { $xy = "[  ?,  ?] " }
    $out.Add($xy + $text)
}
$outFile = Join-Path $env:TEMP "ocr_result.txt"
[System.IO.File]::WriteAllLines($outFile, $out, (New-Object System.Text.UTF8Encoding $false))
Write-Host "  已写入 $outFile （共 $($result.Lines.Count) 行）"

Remove-Item $shot -ErrorAction SilentlyContinue
