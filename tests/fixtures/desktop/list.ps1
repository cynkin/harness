# Eval fixture: a list of orders and a tree of folders (docs/designs/native-suite.md).
# The list's rows are ListItems whose cells UI Automation shows as Edits; the walk
# collects the rows, never the cells (open issue 18). The title reports both
# controls: "[cuse] Orders" when ready, then "[cuse] Selected: <order>, expanded=<folders>".
#
# Every control is made in script scope; see menu.ps1 for why.
#
# Run by the bench as: powershell -NoProfile -STA -ExecutionPolicy Bypass -File list.ps1
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$font = New-Object System.Drawing.Font("Segoe UI", 14)
$form = New-Object System.Windows.Forms.Form
$form.Text = "[cuse] Orders"
$form.Font = $font
$form.Width = 1000
$form.Height = 600
$form.StartPosition = "CenterScreen"

$listLabel = New-Object System.Windows.Forms.Label
$listLabel.Text = "Orders"; $listLabel.Left = 30; $listLabel.Top = 20; $listLabel.Width = 300
$form.Controls.Add($listLabel)

$list = New-Object System.Windows.Forms.ListView
$list.View = "Details"
$list.FullRowSelect = $true
$list.HideSelection = $false
$list.MultiSelect = $false
$list.Left = 30; $list.Top = 60; $list.Width = 520; $list.Height = 300
$list.AccessibleName = "Orders"
[void]$list.Columns.Add("Order", 140)
[void]$list.Columns.Add("Customer", 200)
[void]$list.Columns.Add("Total", 140)
foreach ($row in @(@("A-1041", "Rao", "12.00"), @("A-1042", "Chen", "30.50"), @("A-1043", "Okafor", "8.25"))) {
    $item = New-Object System.Windows.Forms.ListViewItem($row[0])
    [void]$item.SubItems.Add($row[1])
    [void]$item.SubItems.Add($row[2])
    [void]$list.Items.Add($item)
}
$form.Controls.Add($list)

$treeLabel = New-Object System.Windows.Forms.Label
$treeLabel.Text = "Folders"; $treeLabel.Left = 600; $treeLabel.Top = 20; $treeLabel.Width = 300
$form.Controls.Add($treeLabel)

$tree = New-Object System.Windows.Forms.TreeView
$tree.Left = 600; $tree.Top = 60; $tree.Width = 340; $tree.Height = 300
$tree.AccessibleName = "Folders"
$current = $tree.Nodes.Add("Current")
[void]$current.Nodes.Add("This week")
$archive = $tree.Nodes.Add("Archive")
[void]$archive.Nodes.Add("2025")
[void]$archive.Nodes.Add("2024")
$form.Controls.Add($tree)

$status = New-Object System.Windows.Forms.Label
$status.Left = 30; $status.Top = 400; $status.Width = 900; $status.Height = 40
$status.ForeColor = [System.Drawing.Color]::DarkGreen
$form.Controls.Add($status)

# The same few lines in each handler rather than a function they share, so no
# handler depends on anything but script-scope variables.
$list.Add_SelectedIndexChanged({
    $sel = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { "none" }
    $exp = ($tree.Nodes | Where-Object { $_.IsExpanded } | ForEach-Object { $_.Text }) -join "+"
    if (-not $exp) { $exp = "none" }
    $form.Text = "[cuse] Selected: $sel, expanded=$exp"
    $status.Text = "Selected: $sel, expanded: $exp"
})
$tree.Add_AfterExpand({
    $sel = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { "none" }
    $exp = ($tree.Nodes | Where-Object { $_.IsExpanded } | ForEach-Object { $_.Text }) -join "+"
    if (-not $exp) { $exp = "none" }
    $form.Text = "[cuse] Selected: $sel, expanded=$exp"
    $status.Text = "Selected: $sel, expanded: $exp"
})
$tree.Add_AfterCollapse({
    $sel = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { "none" }
    $exp = ($tree.Nodes | Where-Object { $_.IsExpanded } | ForEach-Object { $_.Text }) -join "+"
    if (-not $exp) { $exp = "none" }
    $form.Text = "[cuse] Selected: $sel, expanded=$exp"
    $status.Text = "Selected: $sel, expanded: $exp"
})

[void]$form.ShowDialog()
