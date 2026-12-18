#!/usr/bin/env python3
"""Assemble an Airony deployment tree without installing or starting anything."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile

VERSION = '0.1'
# Exact live/versioned identities verified by AIT-01 and AIT-02.
SOURCES = {
    'source/runtime/backend/backend.py': 'd7493780293b7310c73a0aed33b45cb640674d4f1b70e94831b1399ee9e62b11',
    'source/runtime/backend/executor/executor.py': '8e1355ee6771a0a76947bb7e0028f4ca6f2b656ad3bc703194bb75a16f9931b9',
    'source/runtime/backend/integration/integration.py': '0f7c970c1c736259b4cc319129734fcfb7275d59d926832aba4ee5d8f7057d6a',
    'source/runtime/backend/telemetry.py': '283a74a76f0fce662991f19d4960779580ba99112591cd468d5423c3c3743ff4',
    'source/runtime/gateway/backend_client.py': '2ff080d6fcbd39008ff264f87f0ba6212f1aa177e872095821afab1991b83d82',
    'source/runtime/gateway/chat.py': 'c820a28ecbe529b5d8d55db6b3d9984407aae013d7d5710151d738f5b6893c1a',
    'source/runtime/gateway/gateway.py': 'c241d8d3b6aa60702618e253dc96b3d84cc4af0d7ab5827616676755bb49f396',
    'source/runtime/gateway/messages.py': '7ce86e85441052c48fcd8513b7bc25aecf7c03055bb7702ba56074accd0ee380',
    'source/runtime/ipc.py': 'ca142fe66f10b655a1597336cb0f1745e0751521c4a8cbae8aed266d35ff0f4e',
    'deploy/systemd/airony-backend.service': 'a88011ffe8c67a5ec8d2ebe5d6bb0c8c2c17b34f77562a389a70689e5b38837e',
    'deploy/systemd/airony-gateway.service': '3273f23fc05233dc3417b3aa4df4d720e4e7946cef972f87908429c27a7a24af',
    'deploy/tmpfiles/airony.conf': 'c1b8a36403d7f6040e744f779b7b957e222e62a3d8122d818e3ab43857ee2a5c',
}
PLANNER_HASH = '0a8cbc5dbe6e53ce2b79df2db76096f20a594648f8389b3a4692927e76a6f8e5'
PLAN_MAP = {
    'backend-config.json': 'opt/airony/backend/backend-config.json',
    'executor-config.json': 'opt/airony/backend/executor/executor-config.json',
    'integration-config.json': 'opt/airony/backend/integration/integration-config.json',
    'tools.json': 'opt/airony/backend/integration/tools.json',
    'gateway-config.json': 'etc/airony/gateway-config.json',
    'compose.json': 'opt/airony/deployment/compose.json',
    'plan.json': 'opt/airony/deployment/plan.json',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_regular(path):
    require(path.is_file() and not path.is_symlink(), f'Missing or unsafe file: {path.name}')
    return path.read_bytes()


def load_planner(repo):
    path = repo / 'deploy/plan-deployment.py'
    require(sha(read_regular(path)) == PLANNER_HASH, 'Planner source hash mismatch')
    spec = importlib.util.spec_from_file_location('airony_deployment_plan', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verified_plan(repo, plan, planner):
    require(plan.is_dir() and not plan.is_symlink(), 'Invalid plan directory')
    require({p.name for p in plan.iterdir()} == set(PLAN_MAP) | {'SHA256SUMS'}, 'Unexpected plan file inventory')
    raw = {name: read_regular(plan / name) for name in PLAN_MAP}
    expected_manifest = ''.join(f'{sha(raw[n])}  {n}\n' for n in sorted(raw)).encode()
    require(read_regular(plan / 'SHA256SUMS') == expected_manifest, 'Plan manifest mismatch')
    data = {name: json.loads(value) for name, value in raw.items()}
    info = data['plan.json']
    compose = data['compose.json']
    bind, webport, _ = compose['services']['open-webui']['ports'][0].split(':')
    _, ollport, _ = compose['services']['ollama']['ports'][0].split(':')
    lookup = {v: k for k, v in planner.MODEL_ALIASES.items()}
    # Regenerate from declared parameters, then require exact semantic equality.
    # A self-consistent but altered manifest cannot authorize changed security settings.
    regenerated = planner.generate(repo, subnet=info['subnet'], gateway_uid=info['gateway_uid'],
        executor_image_id=info['executor_image_id'], gpu=info['gpu'], webui_bind=bind,
        webui_port=int(webport), ollama_port=int(ollport),
        gateway_port=data['gateway-config.json']['listen_port'],
        models=tuple(lookup[k] for k in info['models']))
    require(data == regenerated, 'Plan differs from regenerated reference configuration')
    return raw


def source_destination(name):
    if name.startswith('source/runtime/'):
        return 'opt/airony/' + name.removeprefix('source/runtime/')
    if name.startswith('deploy/systemd/'):
        return 'etc/systemd/system/' + Path(name).name
    return 'etc/tmpfiles.d/' + Path(name).name


def content(repo, plan, planner, source_hashes=SOURCES):
    raw = verified_plan(repo, plan, planner)
    result = {}
    for name, expected in source_hashes.items():
        value = read_regular(repo / name)
        require(sha(value) == expected, f'Runtime source hash mismatch: {name}')
        result[source_destination(name)] = value
    result.update({dest: raw[name] for name, dest in PLAN_MAP.items()})
    return result


def install_metadata(files):
    return {'version': VERSION, 'status': 'STAGED_NOT_INSTALLED',
            'files': [{'path': name, 'sha256': sha(raw), 'owner': 'root',
                       'group': 'airony-gateway' if name == PLAN_MAP['gateway-config.json'] else 'root',
                       'mode': '0640' if name == PLAN_MAP['gateway-config.json'] else '0644'}
                      for name, raw in sorted(files.items())],
            'required_directories': {'/etc/airony': {'owner': 'root', 'group': 'airony-gateway', 'mode': '0750'}},
            'pending': ['allocate service accounts and verify gateway UID',
                        'generate fresh API key locally with mode 0640 root:airony-gateway',
                        'apply files as root after destination checks',
                        'create Docker network and volumes, configure firewall',
                        'start and validate services', 'register WebUI provider and models']}


def stage(repo, plan, output, planner=None, source_hashes=SOURCES):
    require(output.is_absolute(), 'Output must be an absolute path')
    require(not os.path.lexists(output), 'Output already exists')
    planner = planner or load_planner(repo)
    files = content(repo, plan, planner, source_hashes)
    meta = install_metadata(files)
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    try:
        for name, raw in files.items():
            path = output / 'rootfs' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as handle:
                handle.write(raw)
            path.chmod(0o600)
            require(sha(path.read_bytes()) == sha(raw), 'Staged file verification failed')
        with (output / 'install-manifest.json').open('x') as handle:
            json.dump(meta, handle, indent=2)
            handle.write('\n')
        (output / 'install-manifest.json').chmod(0o600)
    except Exception:
        shutil.rmtree(output)
        raise
    return meta


def selftest(repo):
    planner = load_planner(repo)
    with tempfile.TemporaryDirectory(prefix='airony-assembly-') as temp:
        root = Path(temp)
        args = dict(subnet='172.30.42.0/24', gateway_uid=1234, executor_image_id='sha256:'+'a'*64)
        bundle = planner.generate(repo, **args)
        plan = root / 'plan'
        planner.write_bundle(plan, bundle)
        out = root / 'staged'
        result = stage(repo, plan, out, planner)
        assert len(result['files']) == 19
        assert len(list((out/'rootfs').rglob('*.py'))) == 9
        assert not list(out.rglob('api.key'))
        for item in result['files']:
            path = out/'rootfs'/item['path']
            assert sha(path.read_bytes()) == item['sha256']
        assert result['required_directories']['/etc/airony']['mode'] == '0750'
        assert next(x for x in result['files'] if x['path']==PLAN_MAP['gateway-config.json'])['mode']=='0640'
        print('Exact runtime assembly, destination mapping and permissions metadata: PASS')
        def reject(func):
            try:
                func()
            except ValueError:
                return
            raise AssertionError('Unsafe assembly accepted')
        reject(lambda: stage(repo, plan, out, planner))
        changed = root/'changed'
        bundle['executor-config.json']['network'] = 'host'
        planner.write_bundle(changed, bundle)
        reject(lambda: stage(repo, changed, root/'bad', planner))
        assert not (root/'bad').exists()
        (plan/'tools.json').write_text('[]')
        reject(lambda: stage(repo, plan, root/'bad2', planner))
        assert not (root/'bad2').exists()
        print('Overwrite refusal, altered security settings and manifest tampering: PASS')
    print('RUNTIME ASSEMBLY SELFTEST: PASS')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('selftest','stage'):
        s = sub.add_parser(name)
        s.add_argument('--repo', type=Path, required=True)
        if name == 'stage':
            s.add_argument('--plan', type=Path, required=True)
            s.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    try:
        if args.command == 'selftest':
            selftest(args.repo)
        else:
            print(json.dumps(stage(args.repo, args.plan, args.output), indent=2))
    except (ValueError, OSError, KeyError, TypeError, AssertionError) as error:
        p.exit(1, f'FAIL: {error}\n')


if __name__ == '__main__':
    main()
