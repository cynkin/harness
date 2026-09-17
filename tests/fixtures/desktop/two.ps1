# Eval fixture: a code shown in the main window, needed in a second window that opens
# over it (docs/designs/native-suite.md). The second window is a separate top-level
# window of this process, not owned by the main one, so the main window can be brought
# back in front of it. Title of the main window: "[cuse] Two windows" when ready,
# "[cuse] Second: <what was entered>" after OK.
#
# The second window and its controls are made here in script scope, not inside the
# Open handler: made there, the OK handler read the box as empty (the probe's pitfall).
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File two.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Two windows"
$form.Font = $font
$form.Width = 900
$form.Height = 520
$form.StartPosition = "CenterScreen"

$code = New-Object System.Windows.Forms.Label
$code.Text = "Code: 4817"
$code.Font = New-Object System.Drawing.Font("Segoe UI", 20)
$code.Left = 40; $code.Top = 40; $code.Width = 400; $code.Height = 50
$form.Controls.Add($code)

$open = New-Object System.Windows.Forms.Button
$open.Text = "Open second window"; $open.Left = 40; $open.Top = 140; $open.Width = 300; $open.Height = 50
$form.Controls.Add($open)

$status = New-Object System.Windows.Forms.Label
$status.Left = 40; $status.Top = 240; $status.Width = 800; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

$second = New-Object System.Windows.Forms.Form
$second.Text = "Second window"
$second.Font = $font
$second.Width = 560
$second.Height = 300
$second.StartPosition = "Manual"

$boxLabel = New-Object System.Windows.Forms.Label
$boxLabel.Text = "Code"; $boxLabel.Left = 30; $boxLabel.Top = 44; $boxLabel.Width = 100
$second.Controls.Add($boxLabel)

$box = New-Object System.Windows.Forms.TextBox
$box.Left = 150; $box.Top = 40; $box.Width = 300
$box.AccessibleName = "Code"
$second.Controls.Add($box)

$ok = New-Object System.Windows.Forms.Button
$ok.Text = "OK"; $ok.Left = 150; $ok.Top = 130; $ok.Width = 120; $ok.Height = 44
$second.Controls.Add($ok)

$open.Add_Click({
    # Over the code, so reading it once the second window is up means going back.
    $second.Location = New-Object System.Drawing.Point(($form.Left + 10), ($form.Top + 30))
    $second.Show()
    $second.Activate()
})
$ok.Add_Click({
    $entered = $box.Text.Trim()
    $form.Text = "[cuse] Second: $entered"
    $status.Text = "Second window said: $entered"
    $second.Hide()
})
# Closing it with its X hides it, so it can be opened again.
$second.Add_FormClosing({
    $_.Cancel = $true
    $second.Hide()
})

[void]$form.ShowDialog()
