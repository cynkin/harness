# A plain text editor for the bench's app set (docs/designs/gaps.md item 4): a text box and a
# "Save As..." button that opens Windows' own Save As dialog. Used instead of Notepad, which on
# Windows 11 reopens the person's own tabs in every new window (live, 16 Nov), so a bench run in
# Notepad would read and sit next to the person's notes. Started and stopped by the bench.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File editor_app.ps1 -Out C:\work\editor_app.json
param([Parameter(Mandatory = $true)][string]$Out)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "Notes (bench fixture)"
$form.Size = New-Object System.Drawing.Size(460, 360)
$form.StartPosition = "CenterScreen"

$text = New-Object System.Windows.Forms.TextBox
$text.Multiline = $true
$text.AcceptsReturn = $true
$text.ScrollBars = "Vertical"
$text.AccessibleName = "Text"
$text.Location = New-Object System.Drawing.Point(10, 10)
$text.Size = New-Object System.Drawing.Size(420, 250)
$form.Controls.Add($text)

$status = New-Object System.Windows.Forms.Label
$status.Text = "Not saved"

$status.Location = New-Object System.Drawing.Point(10, 275)
$status.Size = New-Object System.Drawing.Size(300, 22)
$form.Controls.Add($status)

$save = New-Object System.Windows.Forms.Button
$save.Text = "Save As..."
$save.Location = New-Object System.Drawing.Point(330, 272)
$save.Size = New-Object System.Drawing.Size(100, 26)
$save.Add_Click({
    $dialog = New-Object System.Windows.Forms.SaveFileDialog
    $dialog.Title = "Save As"
    $dialog.Filter = "Text files (*.txt)|*.txt|All files (*.*)|*.*"
    $dialog.InitialDirectory = Split-Path -Parent $Out
    if ($dialog.ShowDialog($form) -eq "OK") {
        [System.IO.File]::WriteAllText($dialog.FileName, $text.Text)
        $status.Text = "Saved " + [System.IO.Path]::GetFileName($dialog.FileName)
        $form.Text = [System.IO.Path]::GetFileName($dialog.FileName) + " - Notes (bench fixture)"
    }
})
$form.Controls.Add($save)

[void]$form.ShowDialog()
