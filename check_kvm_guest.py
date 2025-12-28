#!/usr/bin/env python3
import libvirt
import json
import sys
import os
import subprocess

# --- CONFIGURATION ---
URI = "qemu:///system"
CMD_TIMEOUT = 2 

# Nagios Exit Codes
NAGIOS_OK = 0
NAGIOS_WARNING = 1
NAGIOS_CRITICAL = 2
NAGIOS_UNKNOWN = 3

os.environ["LIBVIRT_DEFAULT_URI"] = URI

def run_agent_cmd(dom_name, cmd_json):
    """Fetches supplemental info; failures do not affect Nagios status."""
    try:
        cmd = ["virsh", "--connect", URI, "qemu-agent-command", dom_name, cmd_json]
        result = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=CMD_TIMEOUT)
        return json.loads(result)
    except:
        return None

def get_vm_data():
    try:
        conn = libvirt.openReadOnly(URI)
    except libvirt.libvirtError:
        sys.exit(NAGIOS_UNKNOWN)

    nagios_status = NAGIOS_OK
    table_lines = []
    stats = {"total": 0, "running": 0, "shutoff": 0, "other": 0}
    
    # Table Widths [VM, State, OS, CPU, Mem, Disk, IP]
    widths = [22, 12, 10, 5, 18, 35, 18]
    fmt = "".join(f"{{:<{w}}}" for w in widths)
    total_width = sum(widths)

    # Build Header Array
    table_lines.append(fmt.format("VM NAME", "STATE", "OS", "CPU", "MEM (U/T)", "HDD (Mnt:%)", "IPs"))
    table_lines.append("-" * total_width)

    for dom in conn.listAllDomains():
        stats["total"] += 1
        name = dom.name()
        state, _ = dom.state()
        
        # CPU Count (Hypervisor Level)
        try:
            vcpus = dom.info()[3]
        except:
            vcpus = "?"

        # State mapping
        state_map = {
            libvirt.VIR_DOMAIN_RUNNING: "RUNNING",
            libvirt.VIR_DOMAIN_PAUSED: "PAUSED",
            libvirt.VIR_DOMAIN_SHUTOFF: "SHUT OFF",
            libvirt.VIR_DOMAIN_CRASHED: "CRASHED"
        }
        display_state = state_map.get(state, "OTHER")

        # --- NAGIOS STATUS LOGIC ---
        # Focus strictly on VM State.
        if state == libvirt.VIR_DOMAIN_RUNNING:
            stats["running"] += 1
        elif state == libvirt.VIR_DOMAIN_SHUTOFF:
            stats["shutoff"] += 1
        else:
            stats["other"] += 1
            nagios_status = max(nagios_status, NAGIOS_WARNING)

        # --- GUEST SUPPLEMENTAL INFO (No effect on status) ---
        guest_os, valid_ips, mem_display, hdd_stats = "N/A", [], "N/A", []

        if state == libvirt.VIR_DOMAIN_RUNNING:
            # Memory Details
            try:
                m = dom.memoryStats()
                if 'unused' in m and 'available' in m:
                    u = round((m['available'] - m['unused']) / 1024 / 1024, 2)
                    t = round(dom.info()[1] / 1024 / 1024, 2)
                    mem_display = f"{u}/{t}G"
            except: pass

            # Agent Details
            os_data = run_agent_cmd(name, '{"execute":"guest-get-osinfo"}')
            if os_data:
                guest_os = "Windows" if "win" in os_data.get('return', {}).get('id', '').lower() else "Linux"
                fs_data = run_agent_cmd(name, '{"execute":"guest-get-fsinfo"}')
                if fs_data and 'return' in fs_data:
                    for fs in fs_data['return']:
                        mnt = fs.get('mountpoint', '')
                        if any(x in mnt.lower() for x in ["cdrom", "iso", "sr0", "loop"]): continue
                        tb, ub = fs.get('total-bytes', 0), fs.get('used-bytes', 0)
                        if tb > 0:
                            hdd_stats.append(f"{mnt}:{round((ub/tb)*100, 1)}%")
                
                try:
                    ip_cmd = ["virsh", "--connect", URI, "domifaddr", name, "--source", "agent"]
                    ip_out = subprocess.check_output(ip_cmd, stderr=subprocess.DEVNULL).decode()
                    valid_ips = [l.split()[3].split('/')[0] for l in ip_out.splitlines() if "ipv4" in l and "127.0.0.1" not in l]
                except: pass

        # --- FORMAT MULTI-LINE DATA INTO ARRAY ---
        if not hdd_stats: hdd_stats = ["N/A"]
        if not valid_ips: valid_ips = ["N/A"]
        
        for i in range(max(len(hdd_stats), len(valid_ips))):
            h, ip = (hdd_stats[i] if i < len(hdd_stats) else ""), (valid_ips[i] if i < len(valid_ips) else "")
            if i == 0:
                table_lines.append(fmt.format(name, display_state, guest_os, vcpus, mem_display, h, ip))
            else:
                table_lines.append(fmt.format("", "", "", "", "", h, ip))

    conn.close()
    table_lines.append("-" * total_width)
    table_lines.append(f"SUMMARY: Total:{stats['total']} | Running:{stats['running']} | Shutoff:{stats['shutoff']} | Other:{stats['other']}")
    
    return nagios_status, table_lines

def print_output(status, lines):
    status_text = {0: "OK", 1: "WARNING", 2: "CRITICAL"}.get(status)
    print(f"{status_text}: KVM State Report")
    for line in lines:
        print(line)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "guest":
        s, l = get_vm_data()
        print_output(s, l)
        sys.exit(s)
    else:
        print("Usage: check_kvm_guest.py guest"); sys.exit(NAGIOS_UNKNOWN)