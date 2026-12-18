#!/usr/bin/env python3
"""Airony AIT: read-only preflight for a fresh Linux Docker deployment."""
import argparse
import grp
import ipaddress
import json
import os
import platform
import pwd
import re
import subprocess
from pathlib import Path

VERSION = '0.1'
PRIVATE_NETS = tuple(ipaddress.ip_network(x) for x in
                     ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
PATHS = ('/opt/airony', '/etc/airony', '/run/airony',
         '/etc/systemd/system/airony-backend.service',
         '/etc/systemd/system/airony-gateway.service',
         '/etc/tmpfiles.d/airony.conf')
USERS = ('airony-backend', 'airony-gateway')
GROUPS = (*USERS, 'airony-ipc')
DOCKER = ('docker', '--host', 'unix:///var/run/docker.sock')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def parameters(subnet, bind, ports, gpu):
    net = ipaddress.IPv4Network(subnet, strict=True)
    address = ipaddress.IPv4Address(bind)
    require(16 <= net.prefixlen <= 29 and any(net.subnet_of(n) for n in PRIVATE_NETS),
            'Use an RFC1918 IPv4 network with prefix /16 through /29')
    require(not (address.is_unspecified or address.is_multicast or address.is_reserved
                 or address.is_link_local or address in net), 'Invalid WebUI bind address')
    require(len(ports) == len(set(ports)) == 3 and
            all(type(p) is int and 1024 <= p <= 65535 for p in ports), 'Invalid ports')
    require(gpu in ('cpu', 'nvidia'), 'Invalid GPU profile')
    return net, address


def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=30).strip()


def jrun(*args):
    return json.loads(run(*args))


def exists_name(lookup, name):
    try:
        lookup(name)
        return True
    except KeyError:
        return False


def collect(gpu):
    """No pulls, builds, containers, package changes, service changes or credential reads."""
    os_info = platform.freedesktop_os_release()
    addresses = jrun('ip', '-j', '-4', 'addr', 'show')
    routes = jrun('ip', '-j', '-4', 'route', 'show', 'table', 'all')
    listeners = run('ss', '-H', '-ltn')
    ports = []
    for line in listeners.splitlines():
        columns = line.split()
        require(len(columns) >= 5, 'Unrecognized ss output')
        match = re.search(r':(\d+)$', columns[3])
        require(match is not None, 'Unrecognized TCP listener address')
        ports.append(int(match.group(1)))
    info = jrun(*DOCKER, 'info', '--format', '{{json .}}')
    docker_version = jrun(*DOCKER, 'version', '--format', '{{json .}}')
    compose_version = run(*DOCKER, 'compose', 'version', '--short')
    networks = []
    for network_id in run(*DOCKER, 'network', 'ls', '-q').splitlines():
        n = jrun(*DOCKER, 'network', 'inspect', network_id)[0]
        networks.append({'name': n['Name'], 'subnets': [c['Subnet'] for c in
                         (n.get('IPAM', {}).get('Config') or []) if c.get('Subnet')]})
    objects = []
    for kind, args in [('container', ('ps', '-a', '-q')), ('volume', ('volume', 'ls', '-q')),
                       ('network', ('network', 'ls', '-q'))]:
        label = 'label=com.docker.compose.project=airony'
        for obj in run(*DOCKER, *args, '--filter', label).splitlines():
            objects.append(f'{kind}: {obj}')
    # Exact names can also have been created without Compose labels.
    known_containers = set(run(*DOCKER, 'ps', '-a', '--format', '{{.Names}}').splitlines())
    for name in sorted(known_containers & {'airony-ollama-1', 'airony-open-webui-1'}):
        objects.append(f'container name: {name}')
    known_volumes = set(run(*DOCKER, 'volume', 'ls', '--format', '{{.Name}}').splitlines())
    for name in sorted(known_volumes & {'airony_ollama_data', 'airony_open_webui_data'}):
        objects.append(f'volume name: {name}')
    for n in networks:
        if n['name'] == 'airony_airony':
            objects.append(f'network name: {n["name"]}')
    nvidia = False
    if gpu == 'nvidia' and 'nvidia' in (info.get('Runtimes') or {}):
        try:
            nvidia = bool(run('nvidia-smi', '-L'))
        except (OSError, subprocess.SubprocessError):
            pass
    return {'os': os_info.get('ID'), 'os_version': os_info.get('VERSION_ID'),
            'architecture': platform.machine(), 'docker_os': info.get('OSType'),
            'docker_security': info.get('SecurityOptions') or [],
            'docker_version': docker_version['Server']['Version'], 'compose_version': compose_version,
            'nvidia': nvidia, 'docker_group': exists_name(grp.getgrnam, 'docker'),
            'systemd': Path('/run/systemd/system').is_dir(),
            'addresses': addresses, 'routes': routes, 'ports': ports,
            'networks': networks, 'objects': objects,
            'paths': [p for p in PATHS if os.path.lexists(p)],
            'users': [u for u in USERS if exists_name(pwd.getpwnam, u)],
            'groups': [g for g in GROUPS if exists_name(grp.getgrnam, g)]}


def evaluate(state, *, subnet, bind, ports, gpu):
    net, address = parameters(subnet, bind, ports, gpu)
    blockers = []
    if (state['os'], state['os_version'], state['architecture']) != ('ubuntu', '26.04', 'x86_64'):
        blockers.append('Host is outside the initial Ubuntu 26.04 amd64 reference scope')
    if state['docker_os'] != 'linux' or any('rootless' in x for x in state['docker_security']):
        blockers.append('Reference deployment requires a local rootful Linux Docker daemon')
    if not state['docker_group'] or not state['systemd']:
        blockers.append('Required docker group or systemd runtime not detected')
    addresses = [a for i in state['addresses'] for a in i.get('addr_info', [])
                 if a.get('family') == 'inet']
    if not any(ipaddress.IPv4Address(a['local']) == address for a in addresses):
        blockers.append(f'WebUI bind address not assigned to host: {address}')
    overlaps = set()
    for a in addresses:
        existing = ipaddress.IPv4Interface(f"{a['local']}/{a['prefixlen']}").network
        if net.overlaps(existing):
            overlaps.add(f'host interface: {existing}')
    for r in state['routes']:
        dst = r.get('dst', 'default')
        if dst in ('default', '0.0.0.0/0'):
            continue
        existing = ipaddress.ip_network(dst, strict=False)
        if existing.version == 4 and net.overlaps(existing):
            overlaps.add(f'host route: {existing}')
    for n in state['networks']:
        for s in n['subnets']:
            existing = ipaddress.ip_network(s, strict=False)
            if existing.version == 4 and net.overlaps(existing):
                overlaps.add(f'Docker network {n["name"]}: {existing}')
    blockers.extend(f'Subnet conflict: {x}' for x in sorted(overlaps))
    # Conservative: occupied port on any interface is rejected, even if another bind might work.
    blockers.extend(f'TCP port already listening: {p}' for p in sorted(set(ports) & set(state['ports'])))
    for category in ('paths', 'users', 'groups', 'objects'):
        blockers.extend(f'Existing deployment {category}: {x}' for x in state[category])
    if gpu == 'nvidia' and not state['nvidia']:
        blockers.append('NVIDIA host/runtime prerequisites not detected')
    return {'version': VERSION, 'mode': 'fresh-docker', 'status': 'BLOCKED' if blockers else 'PASS',
            'subnet': str(net), 'webui_bind': str(address), 'ports': list(ports), 'gpu': gpu,
            'host': {k: state[k] for k in ('os', 'os_version', 'architecture', 'docker_version', 'compose_version')},
            'blockers': blockers, 'not_validated': ['registry reachability and image downloads', 'package and runtime version compatibility',
             'GPU container execution', 'model memory and inference', 'firewall and runtime authorization',
             'concurrent changes after preflight']}


def selftest():
    state = {'os': 'ubuntu', 'os_version': '26.04', 'architecture': 'x86_64',
             'docker_os': 'linux', 'docker_security': [], 'docker_version': '29.10.1',
             'compose_version': '5.8.1', 'nvidia': False, 'docker_group': True, 'systemd': True,
             'addresses': [{'addr_info': [{'family': 'inet', 'local': '127.0.0.1', 'prefixlen': 8},
                 {'family': 'inet', 'local': '192.168.88.10', 'prefixlen': 24}]}],
             'routes': [{'dst': 'default'}, {'dst': '192.168.88.0/24'}],
             'networks': [{'name': 'bridge', 'subnets': ['172.17.0.0/16', 'fd00::/64']}],
             'ports': [22], 'objects': [], 'paths': [], 'users': [], 'groups': []}
    args = {'subnet': '172.30.42.0/24', 'bind': '127.0.0.1', 'ports': (3000, 11434, 8090), 'gpu': 'cpu'}
    def check(changes=None, params=None):
        return evaluate(state | (changes or {}), **(args | (params or {})))
    require(check()['status'] == 'PASS', 'Clean CPU fixture rejected')
    require(check({'nvidia': True}, {'gpu': 'nvidia'})['status'] == 'PASS', 'NVIDIA fixture rejected')
    require(check({'paths': ['/opt/airony']})['status'] == 'BLOCKED', 'Existing path accepted')
    require(check({'users': ['airony-gateway'], 'groups': ['airony-ipc'], 'objects': ['volume']})['status'] == 'BLOCKED', 'Existing identities accepted')
    require(check({'ports': [3000]})['status'] == 'BLOCKED', 'Port conflict accepted')
    require(check({'routes': [{'dst': '172.30.0.0/16'}]})['status'] == 'BLOCKED', 'Route overlap accepted')
    require(check({'networks': [{'name': 'test', 'subnets': ['172.30.42.128/25']}]})['status'] == 'BLOCKED', 'Docker overlap accepted')
    require(check(params={'subnet': '192.168.88.0/25'})['status'] == 'BLOCKED', 'Interface overlap accepted')
    require(check(params={'bind': '192.168.88.11'})['status'] == 'BLOCKED', 'Missing address accepted')
    require(check(params={'gpu': 'nvidia'})['status'] == 'BLOCKED', 'Missing GPU accepted')
    require(check({'os_version': '24.04'})['status'] == 'BLOCKED', 'Unsupported host accepted')
    require(check({'docker_group': False})['status'] == 'BLOCKED', 'Missing docker group accepted')
    require(check({'systemd': False})['status'] == 'BLOCKED', 'Missing systemd accepted')
    require(check({'docker_security': ['name=rootless']})['status'] == 'BLOCKED', 'Rootless Docker accepted')
    for bad in ({'subnet': '8.8.8.0/24'}, {'bind': '0.0.0.0'}, {'ports': (3000, 3000, 8090)}):
        try:
            check(params=bad)
        except ValueError:
            continue
        raise ValueError('Invalid input accepted')
    print('Fresh CPU and NVIDIA fixtures: PASS')
    print('Existing deployments, conflicting networks/ports and missing bind: PASS')
    print('Platform, runtime and invalid input rejection: PASS')
    print('PREFLIGHT SELFTEST: PASS')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('selftest')
    c = sub.add_parser('check')
    c.add_argument('--subnet', required=True)
    c.add_argument('--webui-bind', default='127.0.0.1')
    c.add_argument('--webui-port', type=int, default=3000)
    c.add_argument('--ollama-port', type=int, default=11434)
    c.add_argument('--gateway-port', type=int, default=8090)
    c.add_argument('--gpu', choices=('cpu', 'nvidia'), default='cpu')
    a = p.parse_args()
    if a.command == 'selftest':
        selftest()
        return 0
    args = dict(subnet=a.subnet, bind=a.webui_bind,
                ports=(a.webui_port, a.ollama_port, a.gateway_port), gpu=a.gpu)
    parameters(**args)
    report = evaluate(collect(a.gpu), **args)
    print(json.dumps(report, indent=2))
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        # Do not echo subprocess stderr (may contain machine-specific data).
        raise SystemExit(f'FAIL: {type(exc).__name__}: {exc}') from None
