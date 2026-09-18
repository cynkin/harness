# Eval fixture: a File menu whose Settings... item opens a modal dialog with a Theme
# dropdown and OK / Cancel (docs/designs/native-suite.md). The dialog is a second
# top-level window of this process; the main window keeps its title, which the
# bench reads: "[cuse] Desktop settings" when ready, "[cuse] Saved: theme=..." after OK.
# After OK the main window says "Settings saved (theme=...)": the planner's last step is
# "The Settings window shows that changes have been saved", looked for once the dialog
# has closed, so the words it looks for are on the window that is left.
#
# Every control, the dialog included, is made here in script scope. A handler that
# builds a window and then handles that window's own events cannot see its own
# variables from the nested handler: a probe's second-window OK read its box as empty.
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File menu.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Desktop settings"
$form.Font = $font
$form.Width = 900
$form.Height = 520
$form.StartPosition = "CenterScreen"

$menu = New-Object System.Windows.Forms.MenuStrip
$menu.Font = $font
$fileMenu = New-Object System.Windows.Forms.ToolStripMenuItem("File")
$settingsItem = New-Object System.Windows.Forms.ToolStripMenuItem("Settings...")
[void]$fileMenu.DropDownItems.Add($settingsItem)
[void]$menu.Items.Add($fileMenu)
$form.MainMenuStrip = $menu
$form.Controls.Add($menu)

$status = New-Object System.Windows.Forms.Label
$status.Text = "Theme: Light"
$status.Left = 40; $status.Top = 120; $status.Width = 800; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

$dialog = New-Object System.Windows.Forms.Form
$dialog.Text = "Settings"
$dialog.Font = $font
$dialog.Width = 520
$dialog.Height = 300
$dialog.FormBorderStyle = "FixedDialog"
$dialog.MinimizeBox = $false
$dialog.MaximizeBox = $false
$dialog.StartPosition = "CenterParent"

$themeLabel = New-Object System.Windows.Forms.Label
$themeLabel.Text = "Theme"; $themeLabel.Left = 30; $themeLabel.Top = 44; $themeLabel.Width = 120
$dialog.Controls.Add($themeLabel)

$theme = New-Object System.Windows.Forms.ComboBox
$theme.Left = 170; $theme.Top = 40; $theme.Width = 260
$theme.DropDownStyle = "DropDownList"
[void]$theme.Items.AddRange(@("Light", "Dark"))
$theme.SelectedIndex = 0
$theme.AccessibleName = "Theme"
$dialog.Controls.Add($theme)

$ok = New-Object System.Windows.Forms.Button
$ok.Text = "OK"; $ok.Left = 170; $ok.Top = 150; $ok.Width = 120; $ok.Height = 44
$ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
$dialog.Controls.Add($ok)

$cancel = New-Object System.Windows.Forms.Button
$cancel.Text = "Cancel"; $cancel.Left = 310; $cancel.Top = 150; $cancel.Width = 120; $cancel.Height = 44
$cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
$dialog.Controls.Add($cancel)
$dialog.AcceptButton = $ok
$dialog.CancelButton = $cancel

$settingsItem.Add_Click({
    if ($dialog.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
        $form.Text = "[cuse] Saved: theme=$($theme.SelectedItem)"
        $status.Text = "Settings saved (theme=$($theme.SelectedItem))"
    }
})

[void]$form.ShowDialog()
