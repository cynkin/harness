# A settings-style dialog for the bench's app set (docs/designs/gaps.md item 4): three checkboxes,
# a combo box and Save / Cancel, in plain Windows Forms so UI Automation reads it as it reads any
# Win32 dialog. Not a real system setting: Save writes the choices to -Out as JSON, and nothing else.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File settings_app.ps1 -Out C:\work\settings.json
param([Parameter(Mandatory = $true)][string]$Out)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "Backup Settings (bench fixture)"
$form.Size = New-Object System.Drawing.Size(380, 300)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false

function New-Check($text, $y, $checked) {
    $c = New-Object System.Windows.Forms.CheckBox
    $c.Text = $text; $c.AccessibleName = $text
    $c.Location = New-Object System.Drawing.Point(20, $y)
    $c.Size = New-Object System.Drawing.Size(320, 24)
    $c.Checked = $checked
    $form.Controls.Add($c)
    return $c
}

$auto = New-Check "Back up automatically" 20 $false
$hidden = New-Check "Include hidden files" 50 $true
$compress = New-Check "Compress backups" 80 $false

$label = New-Object System.Windows.Forms.Label
$label.Text = "Backup frequency"
$label.Location = New-Object System.Drawing.Point(20, 120)
$label.Size = New-Object System.Drawing.Size(120, 22)
$form.Controls.Add($label)

$freq = New-Object System.Windows.Forms.ComboBox
$freq.DropDownStyle = "DropDownList"
$freq.AccessibleName = "Backup frequency"
[void]$freq.Items.AddRange(@("Hourly", "Daily", "Weekly", "Monthly"))
$freq.SelectedItem = "Weekly"
$freq.Location = New-Object System.Drawing.Point(150, 118)
$freq.Size = New-Object System.Drawing.Size(160, 24)
$form.Controls.Add($freq)

$status = New-Object System.Windows.Forms.Label
$status.Text = "Not saved"

$status.Location = New-Object System.Drawing.Point(20, 165)
$status.Size = New-Object System.Drawing.Size(320, 22)
$form.Controls.Add($status)

$save = New-Object System.Windows.Forms.Button
$save.Text = "Save"
$save.Location = New-Object System.Drawing.Point(150, 210)
$save.Add_Click({
    $data = [ordered]@{ automatic = $auto.Checked; hidden_files = $hidden.Checked
                        compress = $compress.Checked; frequency = [string]$freq.SelectedItem }
    $data | ConvertTo-Json | Set-Content -Path $Out -Encoding UTF8
    $status.Text = "Saved at " + (Get-Date -Format "HH:mm:ss")
})
$form.Controls.Add($save)

$cancel = New-Object System.Windows.Forms.Button
$cancel.Text = "Cancel"
$cancel.Location = New-Object System.Drawing.Point(240, 210)
$cancel.Add_Click({ $form.Close() })
$form.Controls.Add($cancel)

[void]$form.ShowDialog()
