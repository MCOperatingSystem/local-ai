"""Temporary: what the ARM machine and passt say to each other while it gets its address."""
import os, subprocess, sys, tempfile
os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import vm  # noqa: E402
real = subprocess.run
pcap = "/tmp/net.pcap"


def run(cmd, *a, **k):
    if cmd[0] == vm.QEMU:
        cmd = [*cmd, "-object", f"filter-dump,id=f0,netdev=n0,file={pcap}"]
    if cmd[0] == "passt":
        k.pop("capture_output", None)
        cmd = [c for c in cmd if c != "-q"]
    return real(cmd, *a, **k)


subprocess.run = run
vm.wait_ready = lambda *a: vm.time.sleep(260)
vm.start(memory_mb=2048, cpus=2)
real("ps aux | grep '[p]asst'; sudo tcpdump -nevvv -r " + pcap + " | head -150; sudo dmesg | grep -i 'apparmor.*passt' | tail; "
     "sudo journalctl -t passt --no-pager | tail -40", shell=True)
real(["pkill", "-f", "qemu-system"])
