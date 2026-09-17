# Eval fixture: a notes box and the standard Save As dialog (docs/designs/native-suite.md).
# The dialog opens in the run's workspace, which the bench copies fresh for every run
# and passes as CUSE_WORKSPACE; the bench then checks the file and that nothing else in
# the folder changed. Title: "[cuse] Notes" when ready, "[cuse] Saved: <file name>" after.
#
# Every control is made in script scope; see menu.ps1 for why.
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File save.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

# Never the person's Documents folder: run by hand, it saves into a scratch folder.
$workspace = $env:CUSE_WORKSPACE
if (-not $workspace) {
    $workspace = Join-Path $env:TEMP "cuse-desktop-save"
    [void](New-Item -ItemType Directory -Force $workspace)
}

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Notes"
$form.Font = $font
$form.Width = 900
$form.Height = 560
$form.StartPosition = "CenterScreen"

$notesLabel = New-Object System.Windows.Forms.Label
$notesLabel.Text = "Notes"; $notesLabel.Left = 40; $notesLabel.Top = 30; $notesLabel.Width = 160
$form.Controls.Add($notesLabel)

$notes = New-Object System.Windows.Forms.TextBox
$notes.Multiline = $true
$notes.Left = 40; $notes.Top = 70; $notes.Width = 780; $notes.Height = 240
$notes.AccessibleName = "Notes"
$form.Controls.Add($notes)

$saveAs = New-Object System.Windows.Forms.Button
$saveAs.Text = "Save as..."; $saveAs.Left = 40; $saveAs.Top = 340; $saveAs.Width = 200; $saveAs.Height = 50
$form.Controls.Add($saveAs)

$status = New-Object System.Windows.Forms.Label
$status.Left = 40; $status.Top = 420; $status.Width = 800; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

$dialog = New-Object System.Windows.Forms.SaveFileDialog
$dialog.Filter = "Text files (*.txt)|*.txt"
$dialog.InitialDirectory = $workspace

$saveAs.Add_Click({
    if ($dialog.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
        [System.IO.File]::WriteAllText($dialog.FileName, $notes.Text)
        $leaf = [System.IO.Path]::GetFileName($dialog.FileName)
        $form.Text = "[cuse] Saved: $leaf"
        $status.Text = "Saved ($leaf)"
    }
})

[void]$form.ShowDialog()
