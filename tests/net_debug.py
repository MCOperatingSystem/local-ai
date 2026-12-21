"""Temporary: asks passt for an address the way a virtual computer does, with different options."""
import os, socket, struct, subprocess, tempfile, time


def csum(b):
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    return ~s & 0xffff


def discover():
    mac = bytes.fromhex("525400123456")
    dhcp = struct.pack("!BBBBIHH16s16s192xI", 1, 1, 6, 0, 0x1234, 1, 0, b"", mac, 0x63825363) + \
        bytes([53, 1, 1, 55, 3, 1, 3, 6, 57, 2, 5, 192, 255])
    dhcp += bytes(len(dhcp) % 2)
    udp = struct.pack("!HHHH", 68, 67, 8 + len(dhcp), 0) + dhcp
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, bytes(4), b"\xff" * 4)
    ip = ip[:10] + struct.pack("!H", csum(ip)) + ip[12:]
    return b"\xff" * 6 + mac + b"\x08\x00" + ip + udp


def probe(name, *args, trace=False):
    d = tempfile.mkdtemp()
    sock = d + "/s"
    err = open(d + "/err", "w+")
    p = subprocess.Popen(["passt", "-f", *(["--trace"] if trace else []), "-s", sock, *args], stderr=err, stdout=err)
    for _ in range(40):
        if os.path.exists(sock):
            break
        time.sleep(0.1)
    time.sleep(0.3)
    try:
        s = socket.socket(socket.AF_UNIX)
        s.connect(sock)
        s.settimeout(2)
        f = discover()
        s.sendall(struct.pack("!I", len(f)) + f)
        got = s.recv(65536)
        print(name, "-> answer,", len(got), "bytes", flush=True)
    except OSError as e:
        print(name, "-> nothing:", e, "exit:", p.poll(), flush=True)
    p.kill()
    p.wait()
    err.seek(0)
    if trace:
        print(err.read()[-5000:])


ours = ["--no-map-gw", "-t", "127.0.0.1/45395:22", "-u", "none", "-1"]
probe("ours", *ours)
probe("plain")
probe("no-map-gw", "--no-map-gw")
probe("without no-map-gw", *ours[1:])
probe("without -1", *ours[:-1])
probe("with dns", *ours, "-D", "1.1.1.1")
probe("ipv4 only", *ours, "-4")
probe("ours again", *ours, trace=True)
