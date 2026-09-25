# Eval fixture: an app with more controls than the engine lists at once (240
# buttons in six named groups of 40), read as an outline (agent-desktop's
# skeleton traversal). The button the goal names is in the last group, which
# the outline shows as one row until it is opened. Reports in its title:
# "[cuse] Crowded" when ready, "[cuse] Pressed: S6 Button 17" after a press.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Crowded"
$form.Width = 1500
$form.Height = 900
$form.StartPosition = "CenterScreen"
$form.Font = New-Object System.Drawing.Font("Segoe UI", 7)

for ($g = 1; $g -le 6; $g++) {
    $box = New-Object System.Windows.Forms.GroupBox
    $box.Text = "Section $g"
    $box.Left = 10 + (($g - 1) % 3) * 490; $box.Top = 10 + [math]::Floor(($g - 1) / 3) * 420
    $box.Width = 480; $box.Height = 410
    for ($b = 1; $b -le 40; $b++) {
        $button = New-Object System.Windows.Forms.Button
        $button.Text = "S$g Button $b"
        $button.Left = 8 + (($b - 1) % 4) * 116; $button.Top = 22 + [math]::Floor(($b - 1) / 4) * 38
        $button.Width = 110; $button.Height = 32
        $button.Add_Click({ param($s, $e) $form.Text = "[cuse] Pressed: " + $s.Text })
        $box.Controls.Add($button)
    }
    $form.Controls.Add($box)
}
[void]$form.ShowDialog()
