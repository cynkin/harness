# Investigation fixture: an app with a real bug for the read-only investigator
# (docs/designs/investigator.md). Its settings point the export at a folder
# that does not exist; Export fails, the app logs the stack trace and shows an
# error box. The cause is only in settings.json, which the error does not
# show: Agent Y has to ask for it. Everything it writes is under $Folder (by
# default the folder CUSE_WORKSPACE names). Title: "[cuse] Report exporter".
param([string]$Folder = $env:CUSE_WORKSPACE)
Add-Type -AssemblyName System.Windows.Forms
New-Item -ItemType Directory -Force -Path "$Folder\logs" | Out-Null
$settings = "$Folder\settings.json"
if (-not (Test-Path $settings)) {
    @{ export_folder = "$Folder\exports\2026-10"; format = "csv" } | ConvertTo-Json |
        Set-Content -Path $settings -Encoding UTF8
}
$log = "$Folder\logs\exporter.log"
function Log($line) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $line) }

$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Report exporter"
$form.Width = 420; $form.Height = 200; $form.StartPosition = "CenterScreen"
$label = New-Object System.Windows.Forms.Label
$label.Text = "Monthly report: 42 rows ready"; $label.Left = 20; $label.Top = 20; $label.Width = 360
$button = New-Object System.Windows.Forms.Button
$button.Text = "Export"; $button.Left = 20; $button.Top = 60; $button.Width = 100
$status = New-Object System.Windows.Forms.Label
$status.Left = 20; $status.Top = 110; $status.Width = 380; $status.Text = "Ready"
$button.Add_Click({
    Log "INFO loaded settings from $settings"
    $cfg = Get-Content $settings -Raw | ConvertFrom-Json
    $target = Join-Path $cfg.export_folder "report.csv"
    Log "INFO exporting 42 rows to $target"
    try {
        [System.IO.File]::WriteAllText($target, "id,amount`n1,10`n")
        $status.Text = "Exported"
    } catch {
        Log ("ERROR export failed: " + $_.Exception.GetType().FullName + ": " + $_.Exception.Message)
        Log ("ERROR   at ReportExporter.Export(String target) in exporter.ps1:line 41")
        $status.Text = "Export failed (error 0x80070003)"
        [void][System.Windows.Forms.MessageBox]::Show("Export failed. The report could not be saved.`n`nError 0x80070003",
            "Report exporter", "OK", "Error")
    }
})
$form.Controls.AddRange(@($label, $button, $status))
$form.Add_Shown({ $button.PerformClick() })
[void]$form.ShowDialog()
