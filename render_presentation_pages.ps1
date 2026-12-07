param(
    [Parameter(Mandatory=$true)][string]$PdfPath,
    [Parameter(Mandatory=$true)][string]$OutputDirectory
)
# Local Windows PDF rasterizer for visual QA; no browser or network transport.
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    [Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime] | Out-Null
    [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
    $generic = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1
    } | Select-Object -First 1
    function Await-Operation($operation, $type) {
        $task = $generic.MakeGenericMethod($type).Invoke($null,@($operation))
        $task.Wait()
        $task.Result
    }
    $actionMethod = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and -not $_.IsGenericMethod -and $_.GetParameters().Count -eq 1
    } | Select-Object -First 1
    $source = (Resolve-Path -LiteralPath $PdfPath).Path
    $output = [System.IO.Path]::GetFullPath($OutputDirectory)
    [System.IO.Directory]::CreateDirectory($output) | Out-Null
    $file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($source)) ([Windows.Storage.StorageFile])
    $document = Await-Operation ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
    for ($index=0; $index -lt $document.PageCount; $index++) {
        $name = 'page_{0:D2}.png' -f ($index+1)
        $stream = [System.IO.File]::Create((Join-Path $output $name))
        $random = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
        $page = $document.GetPage($index)
        $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
        $options.DestinationWidth = 1100
        $task = $actionMethod.Invoke($null,@($page.RenderToStreamAsync($random,$options)))
        $task.Wait()
        $random.Dispose()
        $stream.Dispose()
        $page.Dispose()
        Write-Output (Join-Path $output $name)
    }
    # Avoid the Windows Runtime PDF finalizer crash after successful rendering
    # in a short-lived Windows PowerShell host. Every output stream is closed.
    [Environment]::Exit(0)
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    [Environment]::Exit(1)
}
