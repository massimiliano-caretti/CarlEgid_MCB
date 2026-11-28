"""
Recorded outputs for the sysadmin parsers (tests/test_sysadmin_i191_*.py).

Linux samples were recorded on an Ubuntu 24.04 machine with LC_ALL=C (host names, addresses and user names replaced);
the Windows (PowerShell ConvertTo-Json, winget, netsh, ping) and macOS (top -l, launchctl, scutil, ifconfig, log show
ndjson, lsof) samples follow the documented formats of those programs, trimmed to a few rows.
"""

# --------------------------------------------------------------------------- #
# Linux
# --------------------------------------------------------------------------- #

OS_RELEASE = 'PRETTY_NAME="Ubuntu 24.04.4 LTS"\nNAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\n'

MEMINFO = """MemTotal:       65541932 kB
MemFree:         2907264 kB
MemAvailable:   30784612 kB
SwapTotal:      33554428 kB
SwapFree:       23766212 kB
"""

TOP_LINUX = """top - 10:32:04 up 1 day, 16:47,  1 user,  load average: 16.41, 17.09, 15.09
Tasks: 575 total,   6 running, 568 sleeping,   0 stopped,   1 zombie

    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
      1 root      20   0  168000  12000   8000 S   0.0   0.0   0:05.00 systemd
top - 10:32:05 up 1 day, 16:47,  1 user,  load average: 16.41, 17.09, 15.09
Tasks: 575 total,   6 running, 568 sleeping,   0 stopped,   1 zombie
%Cpu(s): 72.8 us,  3.1 sy,  3.8 ni, 18.9 id,  1.4 wa,  0.0 hi,  0.1 si,  0.0 st
MiB Mem :  64005.8 total,   2839.1 free,  33942.7 used,  28163.4 buff/cache
MiB Swap:  32768.0 total,  23209.2 free,   9558.8 used.  30063.1 avail Mem

    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND
2413765 user      20   0   29.9g  18.0g 479756 R  1185  28.8     12,37 python
 376363 user      20   0 1451.7g   1.8g  39228 R 111.8   2.9  14:52.24 code
2765950 root      39  19  400344 162960 111312 R 102.9   0.2   0:23.62 unattended-upgr
"""

SYSTEMCTL_FAILED_JSON = ('[{"unit":"nginx.service","load":"loaded","active":"failed","sub":"failed",'
                         '"description":"A high performance web server and a reverse proxy server"}]')
SYSTEMCTL_FAILED_PLAIN = "nginx.service loaded failed failed A high performance web server\n"
SYSTEMCTL_SHOW_FAILED = """Id=nginx.service
Description=A high performance web server and a reverse proxy server
LoadState=loaded
ActiveState=failed
SubState=failed
UnitFileState=enabled
Result=exit-code
ExecMainStatus=1
NRestarts=0
MainPID=0
FragmentPath=/usr/lib/systemd/system/nginx.service
InactiveEnterTimestamp=Sat 2026-10-11 09:12:03 BST
"""
SYSTEMCTL_SHOW_ACTIVE = SYSTEMCTL_SHOW_FAILED.replace("ActiveState=failed", "ActiveState=active").replace(
    "SubState=failed", "SubState=running").replace("Result=exit-code", "Result=success").replace(
    "ExecMainStatus=1", "ExecMainStatus=0")
SYSTEMCTL_SHOW_MISSING = "LoadState=not-found\nActiveState=inactive\nId=nope.service\n"

JOURNAL_JSON = "\n".join([
    '{"__REALTIME_TIMESTAMP":"1791705901831040","PRIORITY":"3","_SYSTEMD_UNIT":"nginx.service",'
    '"SYSLOG_IDENTIFIER":"nginx","MESSAGE":"nginx: [emerg] bind() to 0.0.0.0:80 failed (98: Address already in use)"}',
    '{"__REALTIME_TIMESTAMP":"1791705902831040","PRIORITY":"3","_SYSTEMD_UNIT":"nginx.service",'
    '"SYSLOG_IDENTIFIER":"nginx","MESSAGE":"nginx: [emerg] bind() to 0.0.0.0:80 failed (98: Address already in use)"}',
    '{"__REALTIME_TIMESTAMP":"1791705903000000","PRIORITY":"3","SYSLOG_IDENTIFIER":"kernel",'
    '"MESSAGE":"Out of memory: Killed process 2380178 (python) total-vm:632188kB"}',
    '{"__REALTIME_TIMESTAMP":"1791705904000000","PRIORITY":"4","SYSLOG_IDENTIFIER":"curl",'
    '"MESSAGE":"retrying https://bob:hunter2@example.org/x with token=abcd1234efgh"}',
    '{"__REALTIME_TIMESTAMP":"1791705905000000","PRIORITY":"6","SYSLOG_IDENTIFIER":"x",'
    '"MESSAGE":[104,105]}',
    'not json',
])

SYSLOG = """Oct 11 09:05:01 host CRON[2400824]: (root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)
Oct 11 09:06:12 host kernel: [12345.678] EXT4-fs error (device sda1): ext4_find_entry:1455: inode #2: comm ls
2026-10-11T09:07:00.123456+01:00 host NetworkManager[812]: <warn>  [1791] dhcp4 (wlo1): request timed out
"""

DF_T = """Filesystem     Type     1024-blocks      Used Available Capacity Mounted on
tmpfs          tmpfs        6554200      5184   6549016       1% /run
/dev/nvme0n1p5 ext4       959908904 892802500  18271948      98% /
/dev/nvme0n1p1 vfat           98304     41829     56475      43% /boot/efi
/dev/sdb1      exfat      976761560 100000000 876761560      11% /media/user/My Disk
"""
DF_I = """Filesystem       Inodes   IUsed    IFree IUse% Mounted on
/dev/nvme0n1p5 61030400 3500572 57529828    6% /
/dev/nvme0n1p1        0       0        0     - /boot/efi
"""

SMARTCTL_JSON = """{"device":{"name":"/dev/sda"},"model_name":"WDC WD10EZEX","smart_status":{"passed":true},
"temperature":{"current":38},"power_on_time":{"hours":21000},
"ata_smart_attributes":{"table":[{"id":5,"name":"Reallocated_Sector_Ct","raw":{"value":12}},
{"id":197,"name":"Current_Pending_Sector","raw":{"value":0}},{"id":9,"name":"Power_On_Hours","raw":{"value":21000}}]},
"smartctl":{"messages":[]}}"""
SMARTCTL_NVME_JSON = """{"device":{"name":"/dev/nvme0"},"model_name":"Samsung SSD 980","smart_status":{"passed":true},
"nvme_smart_health_information_log":{"critical_warning":0,"percentage_used":3,"media_errors":0},
"temperature":{"current":45},"power_on_time":{"hours":5000}}"""
SMARTCTL_NO_RIGHTS = ('{"device":{"name":"/dev/sda"},"smartctl":{"messages":[{"string":"Smartctl open device: '
                      '/dev/sda failed: Permission denied","severity":"error"}]}}')
SMART_SCAN = '{"devices":[{"name":"/dev/sda","type":"sat"},{"name":"/dev/nvme0","type":"nvme"}]}'

DPKG_KERNELS = ("linux-image-5.15.0-25-generic\tii \nlinux-image-6.8.0-138-generic\trc \n"
                "linux-image-6.8.0-139-generic\tii \nlinux-image-7.0.0-31-generic\tiF \n")
JOURNAL_USAGE = "Archived and active journals take up 1.8G in the file system.\n"

IP_ADDR_JSON = ('[{"ifindex":1,"ifname":"lo","flags":["LOOPBACK","UP"],"operstate":"UNKNOWN","addr_info":'
                '[{"family":"inet","local":"127.0.0.1","prefixlen":8}]},{"ifindex":3,"ifname":"wlo1","flags":'
                '["BROADCAST","UP"],"operstate":"UP","addr_info":[{"family":"inet","local":"192.168.1.108",'
                '"prefixlen":24}]},{"ifindex":2,"ifname":"enp4s0","flags":["NO-CARRIER"],"operstate":"DOWN",'
                '"addr_info":[]}]')
IP_ROUTE_JSON = ('[{"dst":"default","gateway":"192.168.1.254","dev":"wlo1","protocol":"dhcp","metric":600},'
                 '{"dst":"192.168.1.0/24","dev":"wlo1","protocol":"kernel","scope":"link"}]')
RESOLVECTL = """Global
         Protocols: -LLMNR -mDNS -DNSOverTLS DNSSEC=no/unsupported

Link 3 (wlo1)
Current DNS Server: 192.168.1.254
       DNS Servers: 192.168.1.254 2a00:23c8::1
"""
RESOLV_CONF = "# generated\nnameserver 127.0.0.53\noptions edns0\n"
SS = """udp UNCONN 0      0       127.0.0.53%lo:53    0.0.0.0:*
tcp LISTEN 0      4096          0.0.0.0:22    0.0.0.0:* users:(("sshd",pid=1201,fd=3))
tcp LISTEN 0      511           [::]:8080    [::]:*
tcp LISTEN 0      128         127.0.0.1:631    0.0.0.0:* users:(("cupsd",pid=990,fd=7),("cupsd",pid=991,fd=7))
"""
NMCLI_WIFI = " :NeighbourNet:87:WPA2 WPA3\n*:HomeNet\\:5G:28:WPA2\n"
NMCLI_DEVICES = "wlo1:wifi:connected:HomeNet\nenp4s0:ethernet:unavailable:\nlo:loopback:connected (externally):lo\n"
PING_OK = """PING 192.168.1.254 (192.168.1.254) 56(84) bytes of data.
--- 192.168.1.254 ping statistics ---
2 packets transmitted, 2 received, 0% packet loss, time 1002ms
rtt min/avg/max/mdev = 1.258/1.996/2.734/0.738 ms
"""
PING_LOST = "--- 10.0.0.1 ping statistics ---\n2 packets transmitted, 0 received, 100% packet loss, time 1030ms\n"

APT_UPGRADABLE = """Listing...
alsa-ucm-conf/noble-updates,noble-updates 1.2.10-1ubuntu5.15 all [upgradable from: 1.2.10-1ubuntu5.14]
apparmor/noble-updates 4.0.1really4.0.1-0ubuntu0.24.04.8 amd64 [upgradable from: 4.0.1really4.0.1-0ubuntu0.24.04.7]
"""
DPKG_STATUS = ("ii \tcoreutils\t9.4-3ubuntu6.3\nrc \told-lib\t1.0\niU \tlinux-generic-hwe-24.04\t7.0.0-34\n"
               "iF \tlinux-image-7.0.0-34-generic\t7.0.0-34.34\niHR\tbroken-pkg\t2.0\n")
APT_POLICY = """curl:
  Installed: 8.5.0-2ubuntu10.14
  Candidate: 8.5.0-2ubuntu10.15
  Version table:
"""
PROC_LOCKS = ("1: POSIX  ADVISORY  WRITE 4242 103:05:43516563 0 EOF\n"
              "2: POSIX  ADVISORY  READ 2192369 103:05:37771686 128 128\n")
DNF_CHECK_UPDATE = """
kernel.x86_64                     6.10.6-200.fc40                   updates
openssl-libs.x86_64               1:3.2.2-3.fc40                    updates
Obsoleting Packages
"""
PACMAN_QU = "linux 6.10.5.arch1-1 -> 6.10.6.arch1-1\nfirefox 129.0-1 -> 129.0.1-1\n"
ZYPPER_UPDATES = """S | Repository | Name   | Current Version | Available Version | Arch
--+------------+--------+-----------------+-------------------+-------
v | repo-oss   | vim    | 9.1.0-1.1       | 9.1.0-2.1         | x86_64
"""

LSPCI_K = """00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics] [8086:46a6] (rev 0c)
\tSubsystem: Micro-Star International Co., Ltd. [MSI] Alder Lake-P GT2 [1462:1333]
\tKernel driver in use: i915
\tKernel modules: i915, xe
00:14.3 Network controller [0280]: Intel Corporation Alder Lake-P PCH CNVi WiFi [8086:51f0] (rev 01)
\tKernel modules: iwlwifi
00:1f.0 ISA bridge [0601]: Intel Corporation Alder Lake PCH eSPI Controller [8086:5182] (rev 01)
04:00.0 Ethernet controller [0200]: Realtek Semiconductor RTL8111/8168 [10ec:8168] (rev 15)
\tKernel driver in use: r8169
\tKernel modules: r8169
"""
LSUSB = ("Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub\n"
         "Bus 001 Device 002: ID 046d:c534 Logitech, Inc. Unifying Receiver\n")
LSMOD = "Module                  Size  Used by\nnvidia_uvm           4956160  2\nnvidia              60000000  523 nvidia_uvm,nvidia_modeset\n"

ANALYZE = ("Startup finished in 6.560s (firmware) + 8.505s (loader) + 2.844s (kernel) + 14.367s (userspace) = "
           "32.278s \ngraphical.target reached after 14.054s in userspace.\n")
BLAME = "1min 1.407s apt-daily-upgrade.service\n     6.267s plymouth-quit-wait.service\n   512ms foo.service\n"
LIST_BOOTS = ('[{"index":-1,"boot_id":"a","first_entry":1789364333684603,"last_entry":1789372683252887},'
              '{"index":0,"boot_id":"b","first_entry":1789374649412049,"last_entry":1789632665401357}]')

UNIT_FILE = """[Unit]
Description=Backup job
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/backup --to /mnt/nas
Environment=API_TOKEN=s3cr3tvalue123
Environment=LOG=1

[Install]
WantedBy=multi-user.target
"""
FSTAB = """# /etc/fstab
UUID=00000000-dead-beef-0000-000000000000 /mnt/nas cifs credentials=/etc/smb-cred,password=hunter2 0 0
/swapfile none swap sw 0 0
"""
NMCONNECTION = "[connection]\nid=HomeNet\ntype=wifi\n\n[wifi-security]\nkey-mgmt=wpa-psk\npsk=SuperSecretWifi\n"
CRONTAB = "SHELL=/bin/bash\n# m h dom mon dow command\n*/5 * * * * /usr/bin/backup.sh\n@reboot /opt/start.sh\n"
SOURCES_DEB822 = """Types: deb
URIs: http://archive.ubuntu.com/ubuntu/
Suites: noble noble-updates
Components: main universe

Types: deb
URIs: http://ppa.example.org/x
Suites: noble
Components: main
Enabled: no
"""
SSHD_CONFIG = "# comment\nPort 22\nPermitRootLogin no\nPasswordAuthentication yes\n"
DMESG = "[    1.234] ACPI: bus type PCI registered\n[  123.456] ata1.00: failed command: READ FPDMA QUEUED\n"
REG_EXPORT = ("Windows Registry Editor Version 5.00\r\n\r\n[HKEY_CURRENT_USER\\Software\\Demo]\r\n"
              "\"Name\"=\"value\"\r\n\"Password\"=\"hunter2\"\r\n").encode("utf-16")
WINGET_EXPORT = ('{"$schema":"https://aka.ms/winget-packages.schema.2.0.json","CreationDate":"2026-10-01",'
                 '"Sources":[{"Packages":[{"PackageIdentifier":"Git.Git"},{"PackageIdentifier":"Mozilla.Firefox"}],'
                 '"SourceDetails":{"Name":"winget"}}]}')
BREWFILE = 'tap "homebrew/bundle"\nbrew "git"\nbrew "smartmontools"\ncask "firefox"\n'

# --------------------------------------------------------------------------- #
# Windows (PowerShell ConvertTo-Json -Compress, native tools)
# --------------------------------------------------------------------------- #

WIN_OVERVIEW = ('{"caption":"Microsoft Windows 11 Pro","version":"10.0.22631","build":"22631","uptime_s":93784,'
                '"ram_total":17179869184,"ram_free":1073741824,"virtual_total":25769803776,'
                '"virtual_free":4294967296,"cpu_name":"Intel(R) Core(TM) i7-1165G7","cores":8,"cpu_load":97,'
                '"gpus":["Intel(R) Iris(R) Xe Graphics (driver 31.0.101.4502)"],'
                '"processes":[{"pid":4321,"command":"chrome","rss":2147483648,"cpu":45.5},'
                '{"pid":888,"command":"MsMpEng","rss":314572800,"cpu":120.0}]}')
WIN_SERVICES_FAILED = ('[{"Name":"Spooler","DisplayName":"Print Spooler","State":"Stopped","StartMode":"Auto",'
                       '"ExitCode":1067,"ProcessId":0},{"Name":"gupdate","DisplayName":"Google Update",'
                       '"State":"Stopped","StartMode":"Auto","ExitCode":0,"ProcessId":0}]')
WIN_SERVICE_ONE = ('{"service":{"Name":"Spooler","DisplayName":"Print Spooler","State":"Stopped","StartMode":"Auto",'
                   '"ExitCode":1067,"ServiceSpecificExitCode":0,"ProcessId":0,"PathName":"C:\\\\Windows\\\\System32'
                   '\\\\spoolsv.exe"},"events":[{"time":"2026-10-11T09:00:00.0000000+02:00","level":2,'
                   '"message":"The Print Spooler service terminated unexpectedly."}]}')
WIN_EVENTS = ('[{"time":"2026-10-11T09:00:00.0000000+02:00","level":2,"provider":"disk","id":7,"log":"System",'
              '"message":"The device, \\\\Device\\\\Harddisk0\\\\DR0, has a bad block."},'
              '{"time":"2026-10-11T09:05:00.0000000+02:00","level":3,"provider":"DNS Client Events","id":1014,'
              '"log":"System","message":"Name resolution for the name example.com timed out."},'
              '{"time":"2026-10-11T09:06:00.0000000+02:00","level":1,"provider":"Microsoft-Windows-Kernel-Power",'
              '"id":41,"log":"System","message":"The system has rebooted without cleanly shutting down first."}]')
WIN_DISKS = ('{"volumes":[{"DriveLetter":"C","FileSystemLabel":"OS","FileSystem":"NTFS","HealthStatus":"Healthy",'
             '"SizeRemaining":5368709120,"Size":255999868928}],"disks":[{"FriendlyName":"NVMe SAMSUNG",'
             '"MediaType":"SSD","HealthStatus":"Warning","OperationalStatus":"OK","Size":256060514304}],'
             '"events":[{"time":"2026-10-11T09:00:00.0000000+02:00","level":2,"provider":"disk","id":7,'
             '"message":"bad block"}]}')
WIN_NETWORK = ('{"interfaces":[{"name":"Wi-Fi","state":"Up","addresses":["192.168.1.20"],"gateway":["192.168.1.1"],'
               '"dns":["192.168.1.1"]}],"ports":[{"proto":"tcp","address":"0.0.0.0","port":"445",'
               '"process":"System (pid 4)"},{"proto":"tcp","address":"127.0.0.1","port":"5939",'
               '"process":"TeamViewer (pid 3100)"}]}')
NETSH_WLAN = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    State                  : connected
    SSID                   : HomeNet
    Authentication         : WPA2-Personal
    Signal                 : 31%
"""
PING_WINDOWS = """Ping statistics for 192.168.1.1:
    Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = 2ms, Maximum = 4ms, Average = 3ms
"""
WIN_PNP = ('[{"Name":"Realtek PCIe GbE Family Controller","PNPClass":"Net","ConfigManagerErrorCode":28,'
           '"Status":"Error","DeviceID":"PCI\\\\VEN_10EC"},{"Name":"Bluetooth","PNPClass":"Bluetooth",'
           '"ConfigManagerErrorCode":22,"Status":"Error","DeviceID":"USB\\\\VID_8087"}]')
WINGET_LIST = """Name           Id           Version   Available Source
-----------------------------------------------------------
Git            Git.Git      2.45.1    2.46.0    winget
"""
WIN_BOOT = ('{"events":[{"time":"2026-10-10T08:00:00.0000000+02:00","id":6008,"message":"The previous system shutdown '
            'at 07:58 was unexpected."},{"time":"2026-10-10T08:00:01.0000000+02:00","id":6005,"message":"The Event '
            'log service was started."}],"boots":[{"time":"2026-10-10T08:01:00.0000000+02:00","boot_ms":"48210"}]}')

# --------------------------------------------------------------------------- #
# macOS
# --------------------------------------------------------------------------- #

TOP_MACOS = """Processes: 512 total, 3 running, 509 sleeping, 2104 threads
2026/10/11 10:00:00
PID    COMMAND          %CPU MEM    USER
1      launchd          0.0  12M    root
Processes: 512 total, 3 running, 509 sleeping, 2104 threads
2026/10/11 10:00:01
Load Avg: 2.10, 1.90, 1.80
PID    COMMAND          %CPU MEM    USER
812    Google Chrome H  92.5 1024M+ alice
95     WindowServer     12.0 300M   _windowserver
"""
SWAPUSAGE = "vm.swapusage: total = 2048.00M  used = 1536.00M  free = 512.00M  (encrypted)\n"
BOOTTIME = "{ sec = 1700000000, usec = 0 } Tue Nov 14 22:13:20 2023\n"
VM_STAT = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:  10000.\n"
           "Pages inactive:  20000.\nPages speculative:  1000.\nPages purgeable:  500.\n")
LAUNCHCTL_LIST = "PID\tStatus\tLabel\n-\t0\tcom.apple.a\n412\t0\tcom.apple.b\n-\t78\thomebrew.mxcl.postgresql@16\n-\t-9\tcom.apple.c\n"
LAUNCHCTL_PRINT = """system/homebrew.mxcl.postgresql@16 = {
\tactive count = 0
\tpath = /Library/LaunchDaemons/homebrew.mxcl.postgresql@16.plist
\tstate = not running
\tlast exit code = 78: EX_CONFIG
\truns = 3
}
"""
LOG_NDJSON = "\n".join([
    "Filtering the log data using \"messageType == error\"",
    '{"timestamp":"2026-10-11 09:00:00.123456+0200","messageType":"Error","processImagePath":"/usr/libexec/mDNSResponder",'
    '"subsystem":"com.apple.mDNSResponder","eventMessage":"DNS query timed out for example.com"}',
    '{"timestamp":"2026-10-11 09:01:00.123456+0200","messageType":"Fault","processImagePath":"/usr/sbin/bluetoothd",'
    '"eventMessage":"Previous shutdown cause: -128"}',
])
IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 192.168.1.30 netmask 0xffffff00 broadcast 192.168.1.255
\tstatus: active
en1: flags=8822<BROADCAST,SMART,SIMPLEX,MULTICAST> mtu 1500
\tstatus: inactive
"""
NETSTAT_RN = """Routing tables

Internet:
Destination        Gateway            Flags        Netif Expire
default            192.168.1.1        UGScg          en0
127                127.0.0.1          UCS            lo0
"""
SCUTIL_DNS = "DNS configuration\n\nresolver #1\n  nameserver[0] : 192.168.1.1\n  nameserver[1] : 1.1.1.1\n"
LSOF_LISTEN = """COMMAND   PID  USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
rapportd  410 alice    4u  IPv4 0x1234567890abcdef      0t0  TCP *:49152 (LISTEN)
postgres  700 alice    7u  IPv6 0x1234567890abcdee      0t0  TCP [::1]:5432 (LISTEN)
"""
BREW_OUTDATED = ('{"formulae":[{"name":"git","installed_versions":["2.45.1"],"current_version":"2.46.0"}],'
                 '"casks":[]}')
SYSTEM_PROFILER = ('{"SPHardwareDataType":[{"machine_model":"Mac14,2","machine_name":"MacBook Air","chip_type":'
                   '"Apple M2","physical_memory":"16 GB"}],"SPDisplaysDataType":[{"sppci_model":"Apple M2"}],'
                   '"SPUSBDataType":[{"_name":"USB31Bus","_items":[{"_name":"USB Keyboard"}]}],'
                   '"SPPCIDataType":[{"_name":"Thunderbolt NIC","sppci_driver_installed":"No"}]}')
