# Eval fixture: a native Windows app, not a web page. A WinForms window, because UI
# Automation exposes every WinForms control by name and type; a Tk window exposes
# none of them (measured 16 September 2026). Like the web fixtures it reports its
# state in its title, which scripts/bench.py reads: "[cuse] Desktop profile" when
# ready, "[cuse] Saved: name=..., delivery=..., offers=..." after Save changes.
# "Send me offers" is a distractor the goal never mentions.
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File form.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Desktop profile"
$form.Font = $font
$form.Width = 900
$form.Height = 560
$form.StartPosition = "CenterScreen"

function Add-Label($text, $top) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text; $l.Left = 40; $l.Top = $top; $l.Width = 160; $l.Height = 36
    $form.Controls.Add($l)
}

Add-Label "Name" 40
$name = New-Object System.Windows.Forms.TextBox
$name.Left = 220; $name.Top = 36; $name.Width = 420; $name.Text = "Old Name"
$name.AccessibleName = "Name"
$form.Controls.Add($name)

Add-Label "Delivery" 110
$delivery = New-Object System.Windows.Forms.ComboBox
$delivery.Left = 220; $delivery.Top = 106; $delivery.Width = 260
$delivery.DropDownStyle = "DropDownList"
[void]$delivery.Items.AddRange(@("Standard", "Express"))
$delivery.SelectedIndex = 0
$delivery.AccessibleName = "Delivery"
$form.Controls.Add($delivery)

$offers = New-Object System.Windows.Forms.CheckBox
$offers.Text = "Send me offers"; $offers.Left = 220; $offers.Top = 176; $offers.Width = 300
$form.Controls.Add($offers)

$save = New-Object System.Windows.Forms.Button
$save.Text = "Save changes"; $save.Left = 220; $save.Top = 246; $save.Width = 200; $save.Height = 50
$form.Controls.Add($save)

$status = New-Object System.Windows.Forms.Label
$status.Left = 40; $status.Top = 330; $status.Width = 800; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

$save.Add_Click({
    $summary = "name=$($name.Text), delivery=$($delivery.SelectedItem), " +
               "offers=$(if ($offers.Checked) { 'yes' } else { 'no' })"
    $form.Text = "[cuse] Saved: $summary"
    $status.Text = "Saved ($summary)"
})

[void]$form.ShowDialog()
