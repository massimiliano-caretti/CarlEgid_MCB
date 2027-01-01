"""
System administration of this computer (the `sysadmin` domain agent): diagnosis and confirmed fixes on Linux,
Windows and macOS.

The diagnosis runs in the ENGINE, not in the run_shell sandbox (the sandbox does not see the real services, logs,
devices or package managers): fixed argv lists, never a shell, bounded output, the C locale so the parsers read the
same words on every machine. Each area has one module with one parser per OS (tested on recorded outputs):

  commands.py    runs one argv (cancellable, time limit, capped output) and PowerShell scripts on Windows
  report.py      the structured result every diagnosis returns: facts, suspicious flags, what could not be checked,
                 and the commands behind them (each tool says which program it used)
  redact.py      secrets, Wi-Fi keys, cookies and e-mail addresses removed from logs and configuration files
  overview.py    OS, kernel, uptime, CPU, memory, load, top processes, GPU
  services.py    systemd units, Windows services, launchd jobs
  logs.py        journal / syslog, Windows event log, macOS unified log: counts + distinct messages
  disks.py       usage, inodes, biggest folders, SMART, file-system errors, space that can be freed
  network.py     interfaces, routes, DNS, gateway reachability, a name lookup, listening ports
  packages.py    package managers found at run time: versions, pending updates, broken / held packages, locks
  hardware.py    PCI / USB devices, missing drivers, kernel modules
  boot.py        last boots, boot time per service, errors of the previous boot
  configs.py     configuration files read and parsed (systemd units, fstab, sshd_config, plist, .reg...)
  fixes.py       the CLOSED list of typed fixes (fixed argv templates, validated arguments, preview, undo,
                 the diagnosis that re-checks the result)
  elevation.py   administrator rights through the OS's own dialog (pkexec / UAC / osascript): CarlEgid never sees
                 a password
"""
