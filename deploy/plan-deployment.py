#!/usr/bin/env python3
"""Airony AIT 0.1: generate a fresh deployment configuration, never apply it."""
import argparse
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

VERSION = '0.1.1'
REF_NAMES = ('backend-config.json', 'executor-config.json',
             'gateway-config.reference.json', 'integration-config.json', 'tools.json')
V4_ALIASES = {'q4': 'qwen3.8-q4-pytools', 'q8': 'qwen3.8-q8-pytools',
                 'qwen4': 'qwen4-best-effort-pytools'}
# Keep the original three configuration fixtures intact.
EXTRA_MODELS = {
    'qwen3.8-q4-best-effort-pytools': {'model': 'qwen3.8:27b-best-effort', 'think': 'medium', 'options': {}},
    'qwen3.8-q8-best-effort-pytools': {'model': 'qwen3.8:27b-q8_0-best-effort', 'think': 'medium', 'options': {}},
}
MODEL_ALIASES = {**V4_ALIASES,
    'q4-best-effort': 'qwen3.8-q4-best-effort-pytools',
    'q8-best-effort': 'qwen3.8-q8-best-effort-pytools',
}
IMAGES = {
    'ollama': 'ollama/ollama@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd',
    'open-webui': 'ghcr.io/open-webui/open-webui@sha256:701dac4f0be2877a5a5907d65f0a04b68e4b9ad2238ab088c295af626df65af5',
}
RUNTIME = ['OLLAMA_FLASH_ATTENTION=1', 'OLLAMA_KV_CACHE_TYPE=f16',
           'OLLAMA_KEEP_ALIVE=30m', 'LLAMA_ARG_LOAD_MODE=none',
           'LLAMA_ARG_CPU_MOE=0', 'LLAMA_ARG_MOE_CACHE_MIB=0',
           'LLAMA_ARG_MOE_CACHE_CPU_SHARE=1.00']
PRIVATE_NETS = tuple(ipaddress.ip_network(x) for x in
                     ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def references(repo):
    root = repo / 'config/reference-v4'
    data = {name: json.loads((root / name).read_text()) for name in REF_NAMES}
    require(data['backend-config.json']['models'] == data['gateway-config.reference.json']['models'],
            'Reference model mappings disagree')
    require(set(data['backend-config.json']['models']) == set(V4_ALIASES.values()),
            'Reference model inventory changed')
    require(data['gateway-config.reference.json']['api_key_file'] == 'api.key',
            'Unexpected key-file reference')
    require(data['executor-config.json']['network'] == 'none', 'Unsafe reference executor network')
    # Verify that image pins and runtime defaults still occur in the versioned reference.
    raw = (repo / 'deploy/compose/docker-compose.yml').read_text()
    for token in [*IMAGES.values(), *RUNTIME]:
        require(token in raw, f'Deployment reference changed: {token}')
    return data


def generate(repo, *, subnet, gateway_uid, executor_image_id, gpu='cpu',
             webui_bind='127.0.0.1', webui_port=3000, ollama_port=11434,
             gateway_port=8090, models=('q4',)):
    ref = references(repo)
    network = ipaddress.IPv4Network(subnet, strict=True)
    require(16 <= network.prefixlen <= 29 and any(network.subnet_of(x) for x in PRIVATE_NETS),
            'Use an RFC1918 IPv4 network with prefix /16 through /29')
    require(type(gateway_uid) is int and 0 < gateway_uid < 4294967295,
            'Gateway must have a non-root numeric UID')
    require(re.fullmatch(r'sha256:[0-9a-f]{64}', executor_image_id) is not None,
            'Executor requires an immutable image ID')
    require(gpu in ('cpu', 'nvidia'), 'GPU profile must be cpu or nvidia')
    bind = ipaddress.IPv4Address(webui_bind)
    require(not (bind.is_unspecified or bind.is_multicast or bind.is_reserved or bind.is_link_local),
            'Use an explicit local IPv4 WebUI bind address')
    require(bind not in network, 'WebUI host bind must be outside the container network')
    ports = (webui_port, ollama_port, gateway_port)
    require(all(type(p) is int and 1024 <= p <= 65535 for p in ports) and len(set(ports)) == 3,
            'Use three distinct unprivileged TCP ports')
    require(bool(models) and len(set(models)) == len(models) and set(models) <= MODEL_ALIASES.keys(),
            'Select at least one distinct reference model')
    gateway_ip, webui_ip, ollama_ip = (str(network.network_address + n) for n in (1, 2, 3))
    backend = copy.deepcopy(ref['backend-config.json'])
    gateway = copy.deepcopy(ref['gateway-config.reference.json'])
    executor = copy.deepcopy(ref['executor-config.json'])
    integration = copy.deepcopy(ref['integration-config.json'])
    available = {**backend['models'], **copy.deepcopy(EXTRA_MODELS)}
    q4 = available[V4_ALIASES['q4']]
    require(q4 == {'model': 'qwen3.8:27b', 'think': 'default', 'options': {}},
            'Unexpected Q4 reference fixture')
    q4['options'] = {'num_ctx': 65536}
    selected = {MODEL_ALIASES[m]: available[MODEL_ALIASES[m]] for m in models}
    backend.update(allowed_peer_uid=gateway_uid, models=selected)
    gateway.update(listen_host=gateway_ip, listen_port=gateway_port,
                   allowed_clients=[webui_ip], models=copy.deepcopy(selected))
    executor['image'] = executor_image_id
    first = next(iter(selected.values()))
    integration.update(api_url=f'http://127.0.0.1:{ollama_port}/api/chat',
                       model=first['model'], think=first['think'])
    ollama = {'image': IMAGES['ollama'], 'restart': 'unless-stopped',
              'ports': [f'127.0.0.1:{ollama_port}:11434'],
              'volumes': ['ollama_data:/root/.ollama'], 'environment': RUNTIME.copy(),
              'networks': {'airony': {'ipv4_address': ollama_ip}}}
    if gpu == 'nvidia':
        ollama['deploy'] = {'resources': {'reservations': {'devices': [
            {'driver': 'nvidia', 'count': 'all', 'capabilities': ['gpu']}]}}}
    webui = {'image': IMAGES['open-webui'], 'restart': 'unless-stopped',
             'ports': [f'{bind}:{webui_port}:8080'],
             'volumes': ['open_webui_data:/app/backend/data'],
             'environment': ['OLLAMA_BASE_URL=http://ollama:11434', 'AIOHTTP_CLIENT_TIMEOUT=7200'],
             'depends_on': ['ollama'], 'networks': {'airony': {'ipv4_address': webui_ip}}}
    compose = {'name': 'airony', 'services': {'ollama': ollama, 'open-webui': webui},
               'volumes': {'ollama_data': {}, 'open_webui_data': {}},
               'networks': {'airony': {'driver': 'bridge', 'ipam': {'config': [
                   {'subnet': str(network), 'gateway': gateway_ip}]}}}}
    info = {'schema': 1, 'generator_version': VERSION, 'status': 'CONFIGURATION_ONLY',
            'gpu': gpu, 'gateway_uid': gateway_uid, 'subnet': str(network),
            'gateway_url_from_webui': f'http://{gateway_ip}:{gateway_port}/v1',
            'ollama_api': integration['api_url'], 'webui_url': f'http://{bind}:{webui_port}',
            'models': selected, 'executor_image_id': executor_image_id,
            'pending_target_checks': ['subnet and port conflicts', 'host bind address',
                'service UID and group membership', 'GPU and Docker support',
                'registry availability and image identity', 'executor image verification',
                'fresh credentials and WebUI provider registration', 'firewall and runtime tests']}
    result = {'compose.json': compose, 'backend-config.json': backend,
              'gateway-config.json': gateway, 'executor-config.json': executor,
              'integration-config.json': integration, 'tools.json': ref['tools.json'],
              'plan.json': info}
    # The reference configs are not altered; no credential is read or created here.
    return result


def write_bundle(output, bundle):
    require(output.is_absolute(), 'Output directory must be absolute')
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, content in bundle.items():
        with (output / name).open('x', encoding='utf-8') as f:
            f.write(json.dumps(content, indent=2) + '\n')
    manifest = ''.join(f'{digest(output / n)}  {n}\n' for n in sorted(bundle))
    (output / 'SHA256SUMS').write_text(manifest, encoding='utf-8')


def compose_check(output, bundle):
    command = ['docker', 'compose', '-f', str(output / 'compose.json'), 'config', '--format', 'json']
    actual = json.loads(subprocess.check_output(command, cwd=output, text=True))
    want = bundle['compose.json']
    require(set(actual['services']) == set(want['services']), 'Compose service mismatch')
    for name, expected in want['services'].items():
        got = actual['services'][name]
        require(got['image'] == expected['image'], 'Compose image mismatch')
        require(got['restart'] == expected['restart'], 'Compose restart mismatch')
        host, published, target = expected['ports'][0].split(':')
        p = got['ports']
        require(len(p) == 1 and p[0]['host_ip'] == host and str(p[0]['published']) == published
                and str(p[0]['target']) == target, 'Compose port mismatch')
        require(got['networks']['airony']['ipv4_address'] == expected['networks']['airony']['ipv4_address'],
                'Compose static IP mismatch')
        require(got['environment'] == dict(x.split('=', 1) for x in expected['environment']),
                'Compose environment mismatch')
        source, target = expected['volumes'][0].split(':', 1)
        v = got['volumes']
        require(len(v) == 1 and v[0]['source'] == source and v[0]['target'] == target
                and v[0]['type'] == 'volume', 'Compose volume mismatch')
        devices = got.get('deploy', {}).get('resources', {}).get('reservations', {}).get('devices', [])
        require(bool(devices) == ('deploy' in expected), 'Compose GPU profile mismatch')
        if devices:
            require(len(devices) == 1 and devices[0]['driver'] == 'nvidia'
                    and devices[0]['count'] in ('all', -1) and devices[0]['capabilities'] == ['gpu'],
                    'Compose GPU reservation mismatch')
    require(actual['networks']['airony']['ipam']['config'] == want['networks']['airony']['ipam']['config'],
            'Compose IPAM mismatch')
    require(set(actual['volumes']) == set(want['volumes']) and
            not any(v.get('external') for v in actual['volumes'].values()), 'Compose volume scope mismatch')
    print('Docker Compose semantic validation: PASS')


def selftest(repo, check_compose=False):
    args = dict(subnet='172.30.42.0/24', gateway_uid=1234,
                executor_image_id='sha256:' + 'a'*64)
    ref = references(repo)
    base = generate(repo, **args)
    require(base['backend-config.json']['models'] == base['gateway-config.json']['models'], 'Alias parity')
    require(list(base['backend-config.json']['models']) == [MODEL_ALIASES['q4']], 'Default model')
    require(base['backend-config.json']['allowed_peer_uid'] == 1234, 'UID substitution')
    require(base['gateway-config.json']['allowed_clients'] == ['172.30.42.2'], 'Allowlist')
    require(base['gateway-config.json']['listen_host'] == '172.30.42.1', 'Bridge gateway')
    require(base['integration-config.json']['think'] == 'default', 'Default reasoning')
    require('deploy' not in base['compose.json']['services']['ollama'], 'CPU profile')
    require(base['executor-config.json'] == {**ref['executor-config.json'], 'image': args['executor_image_id']},
            'Executor limits changed')
    require(base['integration-config.json']['options'] == ref['integration-config.json']['options'],
            'Inference settings changed')
    print('Q4 default, dynamic identities, preserved reference limits: PASS')
    variant = generate(repo, **args, gpu='nvidia', models=('qwen4', 'q8', 'q4'),
                       webui_bind='192.168.88.10', webui_port=3001, ollama_port=11435, gateway_port=8091)
    expected = copy.deepcopy(ref['backend-config.json']['models'])
    expected[V4_ALIASES['q4']]['options'] = {'num_ctx': 65536}
    for part in ('backend-config.json', 'gateway-config.json', 'plan.json'):
        require(variant[part]['models'] == expected, 'Model parity')
        require(base[part]['models'][V4_ALIASES['q4']] == expected[V4_ALIASES['q4']], 'Q4 context')
    require(variant['integration-config.json']['think'] == 'high', 'Reference reasoning')
    require(variant['integration-config.json']['api_url'].endswith(':11435/api/chat'), 'API port')
    require(variant['compose.json']['services']['ollama']['deploy']['resources']['reservations']['devices'][0]['driver'] == 'nvidia', 'GPU')
    print('NVIDIA, optional reference models and nondefault ports: PASS')
    for key in ('q4-best-effort', 'q8-best-effort'):
        test = generate(repo, **args, models=(key,))
        alias = MODEL_ALIASES[key]
        expected = {alias: EXTRA_MODELS[alias]}
        for part in ('plan.json','backend-config.json','gateway-config.json'):
            require(test[part]['models'] == expected, 'Best Effort route')
        require(test['integration-config.json']['think'] == 'medium', 'Best Effort reasoning')
    for changes in ({'gateway_uid': 0}, {'subnet': '8.8.8.0/24'}, {'subnet': '172.30.42.1/24'},
                    {'subnet': '172.30.42.0/30'}, {'executor_image_id': 'latest'},
                    {'gpu': 'unknown'}, {'models': ('q4', 'q4')}, {'models': ()},
                    {'webui_bind': '0.0.0.0'}, {'webui_bind': '172.30.42.5'}, {'webui_port': 8090}):
        try:
            generate(repo, **(args | changes))
        except ValueError:
            continue
        raise RuntimeError(f'Invalid input accepted: {changes}')
    print('Invalid identity, network, image, model and port rejection: PASS')
    with tempfile.TemporaryDirectory(prefix='airony-plan-test-') as tmp:
        root = Path(tmp)
        for label, data in [('cpu', base), ('nvidia', variant)]:
            output = root / label
            write_bundle(output, data)
            for name, expected in data.items():
                require(json.loads((output / name).read_text()) == expected, 'Bundle roundtrip')
            subprocess.run(['sha256sum', '--strict', '--check', '--quiet', 'SHA256SUMS'], cwd=output, check=True)
            if check_compose:
                compose_check(output, data)
            try:
                write_bundle(output, data)
            except FileExistsError:
                pass
            else:
                raise RuntimeError('Existing output overwritten')
    require(references(repo) == ref, 'Reference data changed')
    print('Bundle integrity, overwrite refusal and unchanged reference: PASS')
    print('DEPLOYMENT PLAN SELFTEST: PASS')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('generate', 'selftest'):
        p = sub.add_parser(command)
        p.add_argument('--repo', type=Path, required=True)
        p.add_argument('--check-compose', action='store_true')
        if command == 'generate':
            p.add_argument('--output', type=Path, required=True)
            p.add_argument('--subnet', required=True)
            p.add_argument('--gateway-uid', type=int, required=True)
            p.add_argument('--executor-image-id', required=True)
            p.add_argument('--gpu', choices=('cpu', 'nvidia'), default='cpu')
            p.add_argument('--webui-bind', default='127.0.0.1')
            p.add_argument('--webui-port', type=int, default=3000)
            p.add_argument('--ollama-port', type=int, default=11434)
            p.add_argument('--gateway-port', type=int, default=8090)
            p.add_argument('--model', choices=tuple(MODEL_ALIASES), action='append')
    a = parser.parse_args()
    require(a.repo.is_absolute(), 'Repository path must be absolute')
    if a.command == 'selftest':
        selftest(a.repo, a.check_compose)
    else:
        bundle = generate(a.repo, subnet=a.subnet, gateway_uid=a.gateway_uid,
                          executor_image_id=a.executor_image_id, gpu=a.gpu,
                          webui_bind=a.webui_bind, webui_port=a.webui_port,
                          ollama_port=a.ollama_port, gateway_port=a.gateway_port,
                          models=tuple(a.model or ['q4']))
        write_bundle(a.output, bundle)
        if a.check_compose:
            compose_check(a.output, bundle)
        print(json.dumps(bundle['plan.json'], indent=2))
        print('Configuration generation: PASS (not applied)')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as e:
        raise SystemExit(f'FAIL: {e}') from None
