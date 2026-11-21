param($out)
# A WinForms window for the app tools' tests on cuse's own desktop: a File menu whose items show
# shortcuts (for app_survey) and a button that opens a real Save dialog; whatever path the dialog
# returns gets the word "saved" (for app_file_dialog). Started only by the tests.
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = "cuse dialog fixture"; $f.Width = 420; $f.Height = 240
$menu = New-Object Windows.Forms.MenuStrip
$file = New-Object Windows.Forms.ToolStripMenuItem("&File")
$saveAs = New-Object Windows.Forms.ToolStripMenuItem("Save &As...")
$saveAs.ShortcutKeys = [Windows.Forms.Keys]::Control -bor [Windows.Forms.Keys]::S
$quit = New-Object Windows.Forms.ToolStripMenuItem("E&xit")
$quit.ShortcutKeys = [Windows.Forms.Keys]::Alt -bor [Windows.Forms.Keys]::F4
$file.DropDownItems.Add($saveAs) | Out-Null; $file.DropDownItems.Add($quit) | Out-Null
$menu.Items.Add($file) | Out-Null; $f.MainMenuStrip = $menu; $f.Controls.Add($menu)
$b = New-Object Windows.Forms.Button; $b.Text = "Save as"; $b.Width = 200; $b.Height = 50; $b.Top = 60; $b.Left = 100
$b.Add_Click({
    $d = New-Object Windows.Forms.SaveFileDialog
    if ($d.ShowDialog($f) -eq "OK") { Set-Content -Path $d.FileName -Value "saved" -Encoding ascii }
})
$f.Controls.Add($b)
Set-Content -Path $out -Value "ready" -Encoding ascii
[Windows.Forms.Application]::Run($f)
