import fcntl
import ipaddress
import socket
import struct

SIOCGIFADDR = 0x8915
VIRTUAL_PREFIXES = (
    "lo", "docker", "br-", "veth", "virbr", "vmnet", "vboxnet", "tun", "tap",
    "wg", "zt", "tailscale", "lxc", "lxd", "podman", "cni", "flannel", "kube",
)


def interface_ipv4(name):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            packed = fcntl.ioctl(s.fileno(), SIOCGIFADDR, struct.pack("256s", name[:15].encode()))
        except OSError:
            return None
    return socket.inet_ntoa(packed[20:24])


def default_route_interfaces(route_table="/proc/net/route"):
    try:
        with open(route_table) as f:
            lines = f.readlines()[1:]
    except OSError:
        return []
    routes = []
    for line in lines:
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000":
            continue
        if not int(fields[3], 16) & 1:
            continue
        routes.append((int(fields[6]), fields[0]))
    return [name for _, name in sorted(routes)]


def is_lan_address(ip):
    address = ipaddress.ip_address(ip)
    return address.is_private and not address.is_loopback and not address.is_link_local


def lan_addresses(interfaces=None, routes=None, lookup=interface_ipv4):
    if interfaces is None:
        interfaces = [name for _, name in socket.if_nameindex()]
    if routes is None:
        routes = default_route_interfaces()
    ordered = [name for name in routes if name in interfaces]
    ordered += [name for name in interfaces if name not in ordered]
    found = []
    for name in ordered:
        if name.startswith(VIRTUAL_PREFIXES):
            continue
        ip = lookup(name)
        if ip and is_lan_address(ip) and ip not in found:
            found.append(ip)
    return found or ["127.0.0.1"]
