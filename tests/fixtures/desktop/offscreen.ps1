# Eval fixture: controls off the screen (typesafe's press_offscreen). A list of
# 40 plans of which the first few show, and a panel that scrolls, with its
# "Register" button below its fold. The title says what was done:
# "[cuse] Plans" when ready, "[cuse] Selected: Plan <n>", then
# "[cuse] Registered: Plan <n>".
#
# Every control is made in script scope; see menu.ps1 for why.
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File offscreen.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Plans"
$form.Font = $font
$form.Width = 1000
$form.Height = 600
$form.StartPosition = "CenterScreen"

$list = New-Object System.Windows.Forms.ListView
$list.View = "Details"
$list.FullRowSelect = $true
$list.HideSelection = $false
$list.MultiSelect = $false
$list.Left = 30; $list.Top = 30; $list.Width = 420; $list.Height = 220
$list.AccessibleName = "Plans"
[void]$list.Columns.Add("Plan", 380)
foreach ($n in 1..40) { [void]$list.Items.Add("Plan $n") }
$form.Controls.Add($list)

$panel = New-Object System.Windows.Forms.Panel
$panel.Left = 500; $panel.Top = 30; $panel.Width = 420; $panel.Height = 220
$panel.AutoScroll = $true
$panel.BorderStyle = "FixedSingle"
$panel.AccessibleName = "Terms"
$terms = New-Object System.Windows.Forms.Label
$terms.Text = "Read the terms of the plan below, then register." + ("`n" * 30) + "End of the terms."
$terms.Left = 10; $terms.Top = 10; $terms.Width = 380; $terms.Height = 700
$panel.Controls.Add($terms)
$register = New-Object System.Windows.Forms.Button
$register.Text = "Register"
$register.Left = 10; $register.Top = 720; $register.Width = 160; $register.Height = 40
$panel.Controls.Add($register)
$form.Controls.Add($panel)

$status = New-Object System.Windows.Forms.Label
$status.Left = 30; $status.Top = 400; $status.Width = 900; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

$list.Add_SelectedIndexChanged({
    $sel = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { "none" }
    $form.Text = "[cuse] Selected: $sel"
    $status.Text = "Selected: $sel"
})
$register.Add_Click({
    $sel = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { "none" }
    $form.Text = "[cuse] Registered: $sel"
    $status.Text = "Registered: $sel"
})

[void]$form.ShowDialog()
