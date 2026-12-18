"""Plan and manage optional, source-restricted LAN access to Ollama."""
import ipaddress
import json
import re
import subprocess

Address = ipaddress.IPv4Address
Network = ipaddress.IPv4Network
EXCLUDED = tuple(map(Network, ('0.0.0.0/8', '127.0.0.0/8', '169.254.0.0/16',
                               '224.0.0.0/4', '240.0.0.0/4')))
SOCKET = 'airony-ollama-office.socket'
SERVICE = 'airony-ollama-office.service'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def usable(net):
    return not any(net.overlaps(block) for block in EXCLUDED)


def interfaces(rows):
    """Return assigned IPv4 addresses. Never pick a device by route order."""
    result = []
    for row in rows:
        flags = row.get('flags', [])
        if 'UP' not in flags or 'LOOPBACK' in flags:
            continue
        for addr in row.get('addr_info', []):
            if addr.get('family') != 'inet' or addr.get('scope') != 'global':
                continue
            if addr.get('tentative') or addr.get('dadfailed') or addr.get('deprecated'):
                continue
            ip = Address(addr['local'])
            if usable(Network(str(ip))):
                result.append({'interface': row['ifname'], 'address': str(ip),
                               'prefix': int(addr['prefixlen'])})
    return sorted(result, key=lambda item: (item['interface'], item['address']))


def discover():
    p = subprocess.run(['/usr/sbin/ip', '-j', '-4', 'address', 'show', 'up'],
                       capture_output=True, check=True, timeout=15)
    return interfaces(json.loads(p.stdout))


def build(hosts, listen, clients, docker_subnet, port=11434, public_port=None, device=None):
    require(listen and clients and docker_subnet, 'Specify --listen, --allow and --subnet')
    ip = Address(listen)
    require(usable(Network(str(ip))), 'Choose a unicast LAN address')
    matches = [r for r in hosts if r['address'] == str(ip) and
               (device is None or device == r['interface'])]
    require(len(matches) == 1, 'Select one assigned address and specify --interface if ambiguous')
    nic = matches[0]['interface']
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}', nic) and nic != 'lo',
            'Invalid or unsupported network interface')
    lan = Network((ip, matches[0]['prefix']), strict=False)
    docker = Network(docker_subnet, strict=True)
    require(16 <= docker.prefixlen <= 29 and any(docker.subnet_of(Network(block))
            for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')),
            'Use the runtime Docker subnet (RFC1918, /16 through /29)')
    require(not docker.overlaps(lan), 'Docker subnet overlaps the selected interface')
    external = port if public_port is None else public_port
    require(all(type(n) is int and 1024 <= n <= 65535 for n in (port, external)),
            'Use TCP ports from 1024 to 65535')
    sources = []
    for raw in clients:
        require(re.fullmatch(r'[0-9.]+(?:/[0-9]{1,2})?', raw), 'Use IPv4 addresses or CIDR')
        net = Network(raw, strict=True)
        require(usable(net) and not net.overlaps(docker), 'Invalid client range or Docker overlap')
        if net.prefixlen == 32:
            require(all(net.network_address != Address(h['address']) for h in hosts),
                    'A local server address cannot be a remote client')
            if lan.prefixlen < 31:
                require(net.network_address not in (lan.network_address, lan.broadcast_address),
                        'Invalid client host on the selected LAN')
        require(not any(net.overlaps(previous) for previous in sources), 'Overlapping clients')
        sources.append(net)
    allowed = [str(n) for n in sorted(sources)]
    allow_lines = '\n'.join('IPAddressAllow=' + n for n in allowed)
    socket = f"""[Unit]
Description=Airony Ollama office LAN listener
After=ufw.service

[Socket]
ListenStream={ip}:{external}
BindToDevice={nic}
FreeBind=yes
IPAddressDeny=any
{allow_lines}

[Install]
WantedBy=sockets.target
"""
    service = f"""[Unit]
Description=Airony office to local Ollama
Requires={SOCKET}
After={SOCKET}

[Service]
ExecStart=/usr/lib/systemd/systemd-socket-proxyd 127.0.0.1:{port}
DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_INET AF_UNIX
"""
    def rule(action, source):
        return [action, 'in', 'on', nic, 'proto', 'tcp', 'from', source, 'to', str(ip),
                'port', str(external)]
    # Final evaluation order, not a sequence of insert-at-one commands.
    rules = [rule('allow', str(n.network_address) if n.prefixlen == 32 else str(n))
             for n in sorted(sources)]
    rules.append(rule('deny', 'any'))
    return {'status': 'PLAN_ONLY', 'interface': nic, 'listen': str(ip), 'lan_port': external,
            'ollama_port': port, 'docker_subnet': str(docker), 'allowed': allowed,
            'ufw_evaluation_order': rules, 'units': {SOCKET: socket, SERVICE: service}}


def main(args):
    if args.list_addresses:
        require(not any(v is not None for v in (args.listen, args.interface, args.allow,
                args.subnet, args.lan_port, args.ollama_port)), 'Use --list-addresses alone')
        result = {'status': 'DISCOVERY_ONLY', 'addresses': discover()}
    else:
        require(args.listen and args.allow and args.subnet, 'Specify --listen, --allow and --subnet')
        result = build(discover(), args.listen, args.allow, args.subnet,
                       11434 if args.ollama_port is None else args.ollama_port,
                       args.lan_port, args.interface)
    print(json.dumps(result, indent=2))


def selftest():
    hosts = interfaces([{'ifname': 'eth0', 'flags': ['UP'], 'addr_info': [
        {'family': 'inet', 'scope': 'global', 'local': '192.0.2.10', 'prefixlen': 24}]}])
    args = dict(hosts=hosts, listen='192.0.2.10', clients=['192.0.2.20'],
                docker_subnet='172.30.42.0/24')
    single = build(**args)
    require(single['allowed'] == ['192.0.2.20/32'], 'Unexpected single-client policy')
    require('IPAddressDeny=any\nIPAddressAllow=192.0.2.20/32\n' in single['units'][SOCKET],
            'Unexpected socket policy')
    multiple = build(**dict(args, clients=['198.51.100.0/28', '192.0.2.20'],
                            port=11435, public_port=11436))
    require([r[0] for r in multiple['ufw_evaluation_order']] == ['allow', 'allow', 'deny']
            and '127.0.0.1:11435' in multiple['units'][SERVICE]
            and '192.0.2.10:11436' in multiple['units'][SOCKET], 'Bad ports or rule order')
    invalid = [dict(clients=[s]) for s in ('0.0.0.0/0', '::1', '127.0.0.1', '192.0.2.10',
               '172.30.42.2', '192.0.2.1/24', '192.0.2.255', '224.0.0.1', 'bad')]
    invalid += [dict(clients=[]), dict(clients=['192.0.2.0/24', '192.0.2.20']),
                dict(listen='0.0.0.0'), dict(listen='192.0.2.11'), dict(device='eth1'),
                dict(docker_subnet='192.0.2.0/24'), dict(hosts=hosts * 2),
                dict(port=0), dict(public_port=65536), dict(hosts=[dict(hosts[0], interface='x\nY')])]
    for delta in invalid:
        try:
            build(**dict(args, **delta))
        except ValueError:
            continue
        raise AssertionError('Unsafe or ambiguous LAN input accepted')
    print(f'LAN PLAN SELFTEST: PASS (2 valid, {len(invalid)} rejected)')


# The runtime installer and lan-plan never call the mutating entry point.
import fcntl
import http.client
import os
from pathlib import Path
import stat
import tempfile

UNITS = Path('/etc/systemd/system')
STATE = Path('/var/lib/airony-ollama-lan')
PROXY = '/usr/lib/systemd/systemd-socket-proxyd'


def stored_bytes(path, mode):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1
            and stat.S_IMODE(s.st_mode) == mode, 'Unsafe managed file ' + path.name)
    return path.read_bytes()


def create(path, data, mode):
    with path.open('xb') as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())


def expected_rows(plan):
    prefix = f"{plan['listen']} {plan['lan_port']}/tcp on {plan['interface']} "
    return [prefix + 'ALLOW IN ' + n.removesuffix('/32') for n in plan['allowed']] + [
        prefix + 'DENY IN Anywhere']


def check_target(plan, runtime):
    require(runtime['subnet'] == plan['docker_subnet']
            and runtime['ollama_port'] == plan['ollama_port'],
            'Use the installed Docker subnet and Ollama port')
    require(plan['lan_port'] not in (runtime['webui_port'], runtime['gateway_port']),
            'LAN port conflicts with WebUI or Gateway')


def verify_runtime(a, repo, plan):
    installer, modules = a.load_installer(repo)
    settings = a.verify_install(repo, installer, modules)[0]
    check_target(plan, settings)
    cid = a.run(*a.compose_cmd('ps', '-q', 'ollama'))
    require(re.fullmatch('[a-f0-9]{64}', cid), 'Expected one running Ollama container')
    ref, digest = modules['images'].RUNTIME['ollama']
    local = json.loads(a.run(*a.DOCKER, 'image', 'inspect', ref))[0]
    expected = modules['images'].validate_image(local, digest, ref)['image_id']
    a.check_bindings(json.loads(a.run(*a.DOCKER, 'inspect', cid))[0], 'ollama', settings, expected)
    conn = http.client.HTTPConnection('127.0.0.1', plan['ollama_port'], timeout=5)
    try:
        conn.request('GET', '/api/version')
        response = conn.getresponse()
        require(response.status == 200 and json.loads(response.read(4096))['version'] == '0.40.21',
                'Unexpected local Ollama API')
    finally:
        conn.close()


class Host:
    def __init__(self, activation):
        self.a = activation

    def ctl(self, *args):
        return self.a.run(self.a.SYSTEMCTL, *args)

    def ufw(self, *args):
        return self.a.run(self.a.UFW, *args)

    def firewall(self):
        self.a.firewall_ready(self.ufw('status', 'verbose'))
        result = []
        for line in self.ufw('status', 'numbered').splitlines():
            match = re.match(r'^\s*\[\s*(\d+)\]\s*(.*)$', line)
            if match:
                require(int(match[1]) == len(result)+1, 'Unexpected UFW numbering')
                result.append(' '.join(match[2].split()))
        return result

    def listeners(self, p, active):
        for port in {p['ollama_port'], p['lan_port']}:
            rows = self.a.run('/usr/bin/ss', '-H', '-ltn', f'sport = :{port}').splitlines()
            found = [r.split()[3] for r in rows if r.strip()]
            if port == p['ollama_port']:
                require(f'127.0.0.1:{port}' in found, 'Local Ollama listener missing')
                found.remove(f'127.0.0.1:{port}')
            if active and port == p['lan_port']:
                require(len(found) == 1 and found[0] in (
                    f"{p['listen']}:{port}", f"{p['listen']}%{p['interface']}:{port}"),
                    'Expected one LAN listener')
            else:
                require(not found, 'Port already in use')

    def preflight(self, p, folder):
        require(os.access(PROXY, os.X_OK), 'systemd-socket-proxyd missing')
        self.listeners(p, False)
        for name, text in p['units'].items():
            require(not os.path.lexists(UNITS/name) and
                    self.ctl('show', name, '--property=LoadState', '--value') == 'not-found',
                    'Refusing to replace an existing LAN unit')
            create(folder/name, text.encode(), 0o644)
        self.a.run('/usr/bin/systemd-analyze', 'verify', str(folder/SOCKET), str(folder/SERVICE))
        before = self.firewall()
        require(not re.search(r'\b'+str(p['lan_port'])+r'\b',
                              '\n'.join(before)+'\n'+self.ufw('show', 'added')),
                'Existing UFW rule mentions the LAN port')
        for rule in reversed(p['ufw_evaluation_order']):
            self.ufw('--dry-run', 'insert', '1', *rule)
        return before

    def units(self, p, active):
        for name, text in p['units'].items():
            require(stored_bytes(UNITS/name, 0o644) == text.encode(), 'Unit content changed')
            props = self.ctl('show', name, '--no-pager',
                '--property=LoadState,FragmentPath,DropInPaths,NeedDaemonReload,IPAddressAllow,IPAddressDeny,ActiveState,UnitFileState')
            fields = dict(line.split('=', 1) for line in props.splitlines() if '=' in line)
            require(fields['LoadState'] == 'loaded' and fields['FragmentPath'] == str(UNITS/name)
                    and fields['DropInPaths'] == '' and fields['NeedDaemonReload'] == 'no',
                    'Unexpected unit path, overrides or reload state')
            if name == SOCKET:
                require(set(fields['IPAddressAllow'].split()) == set(p['allowed'])
                        and set(fields['IPAddressDeny'].split()) == {'0.0.0.0/0', '::/0'},
                        'Socket access policy mismatch')
                if active:
                    require(fields['ActiveState'] == 'active' and fields['UnitFileState'] == 'enabled',
                            'LAN socket not active and enabled')
            else:
                require(not fields['IPAddressAllow'] and not fields['IPAddressDeny'],
                        'Unexpected proxy service access policy')

    def stop(self):
        self.ctl('disable', '--now', SOCKET)
        self.ctl('stop', SERVICE)
        for name in (SOCKET, SERVICE):
            require(self.ctl('show', name, '--property=ActiveState', '--value') == 'inactive',
                    'Cannot verify stopped LAN unit')


def remove_units(p, created):
    for name in created:
        require(stored_bytes(UNITS/name, 0o644) == p['units'][name].encode(),
                'Refusing to remove modified unit')
    for name in created:
        (UNITS/name).unlink()


def undo_rules(host, plan, before, count):
    rules = plan['ufw_evaluation_order']
    rows = expected_rows(plan)
    while count:
        require(host.firewall() == rows[-count:] + before, 'UFW drift. Review before removal')
        host.ufw('--force', 'delete', *rules[-count])
        count -= 1
    require(host.firewall() == before, 'Previous UFW rules differ after removal')


def activate(host, plan, before, record):
    rules = plan['ufw_evaluation_order']
    rows = expected_rows(plan)
    installed = []
    inserted = 0
    starting = False
    try:
        for name, content in plan['units'].items():
            create(UNITS/name, content.encode(), 0o644)
            installed.append(name)
        host.ctl('daemon-reload')
        host.units(plan, False)
        require(host.firewall() == before, 'UFW changed during preflight')
        # Insert deny first. Each subsequent rule goes above the previous rule.
        for rule in reversed(rules):
            host.ufw('insert', '1', *rule)
            inserted += 1
            require(host.firewall() == rows[-inserted:] + before, 'UFW rule order or scope changed')
        starting = True
        host.ctl('enable', '--now', SOCKET)
        host.units(plan, True)
        host.listeners(plan, True)
        require(host.firewall() == rows + before, 'Firewall changed while starting socket')
        receipt = {'schema': 1, 'status': 'LAN_ENABLED', 'plan': plan}
        create(record, json.dumps(receipt, sort_keys=True).encode(), 0o600)
    except BaseException:
        try:
            if starting:
                host.stop()
            remove_units(plan, installed)
            host.ctl('daemon-reload')
            undo_rules(host, plan, before, inserted)
            require(not os.path.lexists(record), 'Unexpected receipt')
        except BaseException as recovery:
            raise RuntimeError('Incomplete cleanup. Inspect the LAN units, UFW and local evidence') from recovery
        raise


def managed(host, record, remove):
    require(record.exists(), 'No Airony-managed LAN receipt. Existing manual setups are excluded')
    receipt = json.loads(stored_bytes(record, 0o600))
    require(receipt['schema'] == 1 and receipt['status'] == 'LAN_ENABLED', 'Invalid receipt')
    p = receipt['plan']
    require(p['status'] == 'PLAN_ONLY' and set(p['units']) == {SOCKET, SERVICE},
            'Unexpected managed LAN receipt')
    hosts = [{'address':p['listen'], 'interface':p['interface'], 'prefix':32}]
    require(build(hosts, p['listen'], p['allowed'], p['docker_subnet'],
                  p['ollama_port'], p['lan_port'], p['interface']) == p, 'Receipt data mismatch')
    host.units(p, not remove)
    rows = expected_rows(p)
    current = host.firewall()
    require(current[:len(rows)] == rows, 'Managed UFW rules changed')
    if not remove:
        require(any(h['address'] == p['listen'] and h['interface'] == p['interface']
                    for h in discover()), 'LAN address or device changed')
        host.listeners(p, True)
        return 'LAN_HOST_CHECKED'
    host.stop()
    rows_after = host.a.run('/usr/bin/ss', '-H', '-ltn', f"sport = :{p['lan_port']}")
    require(not any(r.split()[3].split('%')[0].split(':')[0] == p['listen']
                    for r in rows_after.splitlines() if r.strip()), 'LAN listener still present')
    remove_units(p, (SOCKET, SERVICE))
    host.ctl('daemon-reload')
    undo_rules(host, p, current[len(rows):], len(rows))
    record.unlink()
    return 'LAN_DISABLED'


def operate(args, activation):
    require(args.action in ('lan-enable','lan-check','lan-disable'), 'Invalid LAN action')
    require(os.geteuid() == 0 and (args.action == 'lan-check' or args.apply is True),
            'Root and explicit --apply required for LAN changes')
    host = Host(activation)
    if args.action == 'lan-enable':
        require(args.listen and args.allow and args.subnet, 'Specify --listen, --allow and --subnet')
        plan = build(discover(), args.listen, args.allow, args.subnet,
                     11434 if args.ollama_port is None else args.ollama_port,
                     args.lan_port, args.interface)
        verify_runtime(activation, args.repo, plan)
        STATE.mkdir(mode=0o700, exist_ok=True)
    require(STATE.is_dir() and STATE.resolve() == STATE, 'Missing or unsafe LAN state directory')
    s = STATE.stat()
    require(s.st_uid == 0 and stat.S_IMODE(s.st_mode) == 0o700, 'LAN state ownership or mode')
    fd = os.open(STATE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = STATE/'active.json'
        if args.action != 'lan-enable':
            print(managed(host, record, args.action == 'lan-disable'))
            return
        require(not os.path.lexists(record), 'LAN already managed. Use lan-check or lan-disable')
        with tempfile.TemporaryDirectory(dir=STATE) as tmp:
            before = host.preflight(plan, Path(tmp))
        evidence = Path(tempfile.mkdtemp(prefix='attempt-', dir=STATE))
        create(evidence/'plan.json', json.dumps(plan, indent=2).encode(), 0o600)
        create(evidence/'ufw-before.txt', ('\n'.join(before)+'\n').encode(), 0o600)
        print('Local LAN evidence', evidence, flush=True)
        activate(host, plan, before, record)
        print('LAN_ENABLED. Verify access from permitted and excluded clients.')
    finally:
        os.close(fd)
