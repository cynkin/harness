# A window that draws its own targets (no controls UI Automation can name), for the sight bench
# (docs/designs/vision-click.md). Args: layout.json, hits.txt. Each click appends the hit target's
# name, or "miss x,y", to hits.txt, and shows it as an app would: a frame round it, and the title.
param([string]$Layout, [string]$Hits)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$items = Get-Content $Layout -Raw | ConvertFrom-Json
$form = New-Object System.Windows.Forms.Form
$form.Text = "cuse sight bench"
$form.ClientSize = New-Object System.Drawing.Size(760, 520)
$form.StartPosition = "Manual"; $form.Location = New-Object System.Drawing.Point(120, 120)
$panel = New-Object System.Windows.Forms.Panel
$panel.Dock = "Fill"; $panel.BackColor = [System.Drawing.Color]::White
$font = New-Object System.Drawing.Font("Segoe UI", 12)
$script:last = ""
$panel.Add_Paint({
  param($s, $e)
  $g = $e.Graphics
  foreach ($i in $items) {
    $c = [System.Drawing.Color]::FromName($i.color)
    $b = New-Object System.Drawing.SolidBrush($c)
    if ($i.shape -eq "circle") { $g.FillEllipse($b, $i.x, $i.y, $i.w, $i.h) }
    elseif ($i.shape -eq "triangle") {
      $pts = @((New-Object System.Drawing.Point(($i.x + $i.w / 2), $i.y)), (New-Object System.Drawing.Point($i.x, ($i.y + $i.h))), (New-Object System.Drawing.Point(($i.x + $i.w), ($i.y + $i.h))))
      $g.FillPolygon($b, $pts) }
    else { $g.FillRectangle($b, $i.x, $i.y, $i.w, $i.h) }
    if ($i.name -eq $script:last) { $g.DrawRectangle((New-Object System.Drawing.Pen([System.Drawing.Color]::Black, 4)), ($i.x - 4), ($i.y - 4), ($i.w + 8), ($i.h + 8)) }
    if ($i.text) {
      $g.DrawRectangle([System.Drawing.Pens]::Gray, $i.x, $i.y, $i.w, $i.h)
      $g.DrawString($i.text, $font, [System.Drawing.Brushes]::Black, ($i.x + 8), ($i.y + 8)) }
  }
})
$panel.Add_MouseClick({
  param($s, $e)
  $hit = "miss $($e.X),$($e.Y)"
  foreach ($i in $items) { if ($e.X -ge $i.x -and $e.X -lt ($i.x + $i.w) -and $e.Y -ge $i.y -and $e.Y -lt ($i.y + $i.h)) { $hit = $i.name } }
  Add-Content -Path $Hits -Value $hit
  $script:last = $hit
  $form.Text = "cuse sight bench - clicked: $hit"
  $panel.Invalidate()
})
$form.Controls.Add($panel)
$form.Add_Shown({ Set-Content -Path $Hits -Value "ready" })
[System.Windows.Forms.Application]::Run($form)
