"""Read-only answers about this laptop: what is making it slow, what is using its storage, and whether it is
connected.

Nothing here takes text from the model: the planner only picks one of the topics, so these can run without a
Confirm card. They report names and sizes. They never read file contents or process command lines.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from updraft_host.input.executor import Precondition

Check = Callable[[], None]

# A fixed script. The Win32_PerfFormattedData classes are Windows' own performance counters, the numbers Task
# Manager shows. Processes of one program (chrome#1, chrome#2, ...) are added together.
_PERFORMANCE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$os = Get-CimInstance Win32_OperatingSystem
$gb = 1MB
$cpu = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'"
$disk = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'"
$cores = [Environment]::ProcessorCount
$total = $os.TotalVisibleMemorySize / $gb
$used = $total - $os.FreePhysicalMemory / $gb
'CPU in use: {0}% of {1} logical cores' -f $cpu.PercentProcessorTime, $cores
'Memory in use: {0:N1} GB of {1:N1} GB ({2:N0}%)' -f $used, $total, (100 * $used / $total)
if ($disk) { 'Disk busy: {0}%' -f [math]::Min(100, $disk.PercentDiskTime) }
'Time since last restart: {0:N1} days' -f ((Get-Date) - $os.LastBootUpTime).TotalDays
$battery = Get-CimInstance Win32_Battery | Select-Object -First 1
if ($battery) {
    $power = if ($battery.BatteryStatus -eq 1) { 'on battery' } else { 'plugged in' }
    'Battery: {0}%, {1}' -f $battery.EstimatedChargeRemaining, $power
}
$programs = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process |
    Where-Object { $_.Name -notin '_Total', 'Idle' } |
    Group-Object { $_.Name -replace '#\d+$' } | ForEach-Object {
        [pscustomobject]@{
            Name = $_.Name
            Count = $_.Count
            Cpu = ($_.Group | Measure-Object PercentProcessorTime -Sum).Sum / $cores
            GB = ($_.Group | Measure-Object WorkingSetPrivate -Sum).Sum / 1GB
        }
    }
''
'Programs using the most memory:'
$programs | Sort-Object GB -Descending | Select-Object -First 8 | ForEach-Object {
    '  {0}: {1:N1} GB ({2} processes)' -f $_.Name, $_.GB, $_.Count
}
''
'Programs using the most CPU right now:'
$programs | Sort-Object Cpu -Descending | Select-Object -First 6 | ForEach-Object {
    '  {0}: {1:N0}%' -f $_.Name, $_.Cpu
}
"""


# A fixed script too. It prints no Wi-Fi key or name, no hardware (MAC) address and no IP address of this
# PC or its router. It pings the router and 1.1.1.1 and looks up one well-known name, to tell a slow Wi-Fi
# from a slow line from a slow name server.
_NETWORK = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
$profiles = @(Get-NetConnectionProfile)
if ($profiles.Count -eq 0) { 'Windows reports no network connection.' }
foreach ($p in $profiles) {
    $a = Get-NetAdapter -InterfaceIndex $p.InterfaceIndex
    $media = [string]$a.PhysicalMediaType
    $kind = 'other'
    if ($media -match '802\.11') { $kind = 'Wi-Fi' } elseif ($media -match '802\.3') { $kind = 'cable' }
    $facts = $kind, $a.InterfaceDescription, $a.LinkSpeed, $p.IPv4Connectivity
    'Connection: {0} ({1}), link speed {2}, Windows says: {3}' -f $facts
}
$vpn = @(Get-NetAdapter | Where-Object {
    $_.Status -eq 'Up' -and $_.InterfaceDescription -match 'VPN|TAP-|WireGuard|Wintun' })
$vpn += @(Get-VpnConnection | Where-Object { $_.ConnectionStatus -eq 'Connected' })
'VPN active: {0}' -f $(if ($vpn) { 'yes' } else { 'none found' })
$wanted = '^\s*(Signal|Radio type|Band|Channel|Receive rate|Transmit rate)\b'
$wifi = @(netsh wlan show interfaces | Select-String -Pattern $wanted)
$wifi | ForEach-Object { 'Wi-Fi ' + $_.Line.Trim() }
if ($wifi.Count -eq 0) { 'Wi-Fi signal details: none read (cable, no permission, or non-English Windows).' }
function Measure-Ping([string]$label, [string]$target) {
    $ping = New-Object System.Net.NetworkInformation.Ping
    $times = @(1..4 | ForEach-Object {
        $r = $ping.Send($target, 1500)
        if ($r.Status -eq 'Success') { $r.RoundtripTime } })
    if ($times.Count -eq 0) { '{0}: no reply (4 of 4 lost)' -f $label }
    else {
        $average = ($times | Measure-Object -Average).Average
        '{0}: {1:N0} ms on average, {2} of 4 lost' -f $label, $average, (4 - $times.Count)
    }
}
$routes = Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric
$gateway = ($routes | Select-Object -First 1).NextHop
if ($gateway -and $gateway -ne '0.0.0.0') { Measure-Ping 'Reply from your router' $gateway }
Measure-Ping 'Reply from the internet (1.1.1.1)' '1.1.1.1'
$watch = [System.Diagnostics.Stopwatch]::StartNew()
try {
    $null = [System.Net.Dns]::GetHostAddresses('www.microsoft.com')
    'Looking up a web address (DNS): {0} ms' -f $watch.ElapsedMilliseconds
} catch { 'Looking up a web address (DNS): failed' }
"""


def performance(check: Check, timeout_s: float = 40.0) -> str:
    return _run(_PERFORMANCE, "performance numbers", check, timeout_s)


def network(check: Check, timeout_s: float = 40.0) -> str:
    return _run(_NETWORK, "network details", check, timeout_s)


def _run(script: str, what: str, check: Check, timeout_s: float) -> str:
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None:
        raise Precondition("PowerShell is not available")
    with tempfile.TemporaryFile() as out:
        process = subprocess.Popen(  # noqa: S603 - fixed argv and a fixed script
            [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + timeout_s
        try:
            while process.poll() is None:
                check()
                if time.monotonic() > deadline:
                    raise Precondition(f"Windows took too long to report its {what}")
                time.sleep(0.05)
        except BaseException:
            process.kill()
            process.wait()
            raise
        out.seek(0)
        text = out.read().decode("utf-8", errors="replace").strip()
    if not text:
        raise Precondition(f"Windows did not report any {what}")
    return text


def _is_link(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(
        attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def measure(folder: Path, check: Check, deadline: float) -> tuple[int, bool]:
    """Bytes of the files under ``folder``, and whether all of it was counted before ``deadline``.
    Links and junctions are not followed, so nothing is counted twice and there are no loops."""
    total, waiting, seen = 0, [str(folder)], 0
    while waiting:
        check()
        if time.monotonic() > deadline:
            return total, False
        try:
            entries = os.scandir(waiting.pop())
        except OSError:
            continue
        with entries:
            for entry in entries:
                seen += 1
                if seen % 2000 == 0:
                    check()
                    if time.monotonic() > deadline:
                        return total, False
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link(info):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    waiting.append(entry.path)
                else:
                    total += info.st_size
    return total, True


def _places(home: Path) -> list[Path]:
    """The folders worth naming: everything in the user's folder, with AppData opened up one level."""
    places: list[Path] = []
    for parent in (home, home / "AppData" / "Local"):
        try:
            children = list(os.scandir(parent))
        except OSError:
            continue
        for child in children:
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                continue
            path = Path(child.path)
            if stat.S_ISDIR(info.st_mode) and not _is_link(info) and path != home / "AppData":
                if path != home / "AppData" / "Local":
                    places.append(path)
    return places


def storage(check: Check, home: Path | None = None, budget_s: float = 45.0) -> str:
    home = home or Path.home()
    lines = []
    drives = os.listdrives() if hasattr(os, "listdrives") else ["/"]
    for drive in drives:
        try:
            use = shutil.disk_usage(drive)
        except OSError:
            continue
        lines.append(
            f"Drive {drive} {use.used / 1e9:.0f} GB used of {use.total / 1e9:.0f} GB, "
            f"{use.free / 1e9:.0f} GB free"
        )
    places = _places(home)
    end = time.monotonic() + budget_s
    sizes: list[tuple[int, str, bool]] = []
    for index, place in enumerate(places):
        # An equal share of the time that is left, so one huge folder cannot hide all the others.
        now = time.monotonic()
        share = max(0.5, 3 * (end - now) / (len(places) - index))
        size, complete = measure(place, check, min(end, now + share))
        sizes.append((size, str(place.relative_to(home)), complete))
    sizes.sort(reverse=True)
    lines.append("")
    lines.append("Biggest folders in your user folder:")
    for size, name, complete in sizes[:15]:
        more = "" if complete else " or more (still counting when time ran out)"
        lines.append(f"  {name}: {size / 1e9:.1f} GB{more}")
    return "\n".join(lines)


TOPICS = {"performance": performance, "storage": storage, "network": network}


def report(topic: str, check: Check) -> str:
    if topic == "performance":
        return performance(check)
    if topic == "storage":
        return storage(check)
    if topic == "network":
        return network(check)
    raise Precondition(f"I can report on performance, storage or the network, not {topic!r}")
