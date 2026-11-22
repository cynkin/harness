"""gate.pure_read: lines that only read skip the checker's question; anything else keeps it."""
import pytest

from cuse import gate

READS = [
    "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,LinkSpeed,MacAddress | Format-List",
    'Write-Output "=== IP config ==="; Get-NetIPConfiguration | Select-Object InterfaceAlias,'
    "@{n='IPv4';e={$_.IPv4Address.IPAddress}},@{n='GW';e={$_.IPv4DefaultGateway.NextHop}} | Format-List",
    "$w = Get-NetAdapter -Physical | Where-Object { $_.PhysicalMediaType -match '802.3' -or $_.MediaType -match '802.3' }; "
    'if ($w) { Write-Output "found" } else { Write-Output "NONE" }',
    'Import-Module NetTCPIP -ErrorAction SilentlyContinue; Write-Output "=== Gateway ==="; '
    "Test-Connection -ComputerName 192.168.1.1 -Count 4 -ErrorAction SilentlyContinue",
    "Get-ChildItem -Recurse -Filter *.py | Measure-Object | Select-Object Count",
    "git status",
    "git log --oneline -5",
    "ipconfig /all",
    "Get-Content notes.txt | Select-String error",
    "ls -la",
]

CHANGES = [
    "Get-Content a.txt > b.txt",
    "Get-Process | Out-File procs.txt",
    "Get-ChildItem | Remove-Item",
    "Get-ChildItem | ForEach-Object { del $_ }",
    "gci | % { ri $_ }",
    "(Get-Process notepad).Kill()",
    "Get-Service spooler | Stop-Service",
    "[IO.File]::Delete('x.txt')",
    "$s = Get-Service x; $s.Stop()",
    "Set-Content a.txt hi",
    "git push",
    "git status && git commit -m x",
    "git branch -D old",
    "ipconfig /flushdns",
    "python -c \"print(1)\"",
    "iex (Get-Content run.ps1 -Raw)",
    "& .\\tool.exe",
    "Start-Process notepad",
    "netsh wlan show profiles",          # left to risk.py's own netsh rules and the checker
    "echo `rm x`",
    "find . -name '*.tmp' -delete",
    "Get-CimInstance Win32_Process | Invoke-CimMethod -MethodName Terminate",
]


@pytest.mark.parametrize("line", READS)
def test_reads_pass(line, tmp_path):
    assert gate.pure_read(line, str(tmp_path))


@pytest.mark.parametrize("line", CHANGES)
def test_changes_do_not(line, tmp_path):
    assert not gate.pure_read(line, str(tmp_path))


def test_a_read_asks_no_question(tmp_path):
    call = gate.Call()
    gate._shell(call, "Get-NetIPConfiguration | Format-List", str(tmp_path), None)
    assert call.question is None and not call.kinds
