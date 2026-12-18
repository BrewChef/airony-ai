#!/usr/bin/env python3
"""Airony AIT: inspect pinned images or explicitly prepare fresh runtime images."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

VERSION = '0.1'
DOCKER = ('docker', '--host', 'unix:///var/run/docker.sock')
SOURCE_HASHES = {
    'Dockerfile': 'd5abcdc46ad93b1cf575cdb55974fb156aec5a9511a8f773a7b7f1fb84b4f08f',
    'requirements.txt': '08b3919e093473f848131c0b3c4012e3910f24f208097550c2cdbca5e61913fa',
}
# These are the reference runtime identities, confirmed by AIT-02.
RUNTIME = {
    'ollama': ('ollama/ollama@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd',
               'sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd'),
    'open-webui': ('ghcr.io/open-webui/open-webui@sha256:701dac4f0be2877a5a5907d65f0a04b68e4b9ad2238ab088c295af626df65af5',
                   'sha256:701dac4f0be2877a5a5907d65f0a04b68e4b9ad2238ab088c295af626df65af5'),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def image_id(value):
    require(isinstance(value, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', value), 'Invalid image ID')
    return value


def sources(repo):
    result = {}
    for name, expected in SOURCE_HASHES.items():
        path = repo / 'source/python-image' / name
        require(path.is_file() and not path.is_symlink(), f'Missing or unsafe source: {name}')
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, f'Source hash mismatch: {name}')
        result[name] = raw
    compose = (repo / 'deploy/compose/docker-compose.yml').read_text()
    for ref, _ in RUNTIME.values():
        require(ref in compose, 'Reference Compose image mismatch')
    return result


def command(*args, capture=True, timeout=30):
    # Use the explicitly selected local daemon, not a caller-supplied context.
    env = os.environ.copy()
    for key in ('DOCKER_CONTEXT', 'DOCKER_HOST', 'BUILDX_BUILDER', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH'):
        env.pop(key, None)
    return subprocess.run([*DOCKER, *args], check=True, text=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None,
                          env=env, timeout=timeout).stdout


def inspect(ref, run=command):
    data = json.loads(run('image', 'inspect', ref))
    require(isinstance(data, list) and len(data) == 1, 'Unexpected image inspection result')
    return data[0]


def validate_image(data, expected, registry=None, executor=False):
    require(image_id(data['Id']) == image_id(expected), 'Unexpected image identity')
    require(data['Os'] == 'linux' and data['Architecture'] == 'amd64', 'Unexpected image platform')
    if registry is not None:
        require(registry in (data.get('RepoDigests') or []), 'Registry digest not registered locally')
    if executor:
        require(data['Config']['User'] == '10001:10001', 'Unexpected Executor image user')
    return {'image_id': expected, 'platform': 'linux/amd64',
            **({'registry_reference': registry} if registry else {}),
            **({'configured_user': '10001:10001'} if executor else {})}


def local_report(repo, run=command):
    sources(repo)
    report = {}
    for name, (ref, expected) in RUNTIME.items():
        report[name] = validate_image(inspect(ref, run), expected, ref)
    executor = json.loads((repo / 'config/reference-v4/executor-config.json').read_text())['image']
    report['executor'] = validate_image(inspect(image_id(executor), run), executor, executor=True)
    return {'version': VERSION, 'status': 'PASS', 'mode': 'local-inspection', 'images': report,
            'not_validated': ['registry reachability', 'fresh image pulls', 'fresh Executor build', 'runtime execution']}


def prepare(repo, run=command):
    source = sources(repo)
    # Explicit preparation on an installation target. No tags, containers, volumes,
    # or model weights are created by this module; only image pulls/builds.
    report = {}
    for name, (ref, expected) in RUNTIME.items():
        try:
            data = inspect(ref, run)
        except subprocess.CalledProcessError:
            run('pull', '--platform', 'linux/amd64', ref, capture=False, timeout=7200)
            data = inspect(ref, run)
        # A present but mismatching image is an error, not a reason to silently replace it.
        report[name] = validate_image(data, expected, ref)
    with tempfile.TemporaryDirectory(prefix='airony-image-build-') as temp:
        root = Path(temp)
        context = root / 'context'
        context.mkdir()
        for name, raw in source.items():
            (context / name).write_bytes(raw)
        iid = root / 'image-id'
        run('build', '--platform', 'linux/amd64', '--pull', '--iidfile', str(iid),
            str(context), capture=False, timeout=7200)
        built = image_id(iid.read_text().strip())
        report['executor'] = validate_image(inspect(built, run), built, executor=True)
    return {'version': VERSION, 'status': 'PASS', 'mode': 'prepare', 'images': report,
            'executor_image_id': built,
            'not_validated': ['Executor execution and package imports', 'service startup', 'model inference']}


def selftest(repo=None):
    ref, expected = RUNTIME['ollama']
    data = {'Id': expected, 'Os': 'linux', 'Architecture': 'amd64', 'RepoDigests': [ref],
            'Config': {'User': '10001:10001'}}
    require(validate_image(data, expected, ref)['image_id'] == expected, 'Valid runtime rejected')
    require(validate_image(data, expected, executor=True)['configured_user'] == '10001:10001', 'Valid Executor rejected')
    for changes, registry, executor in (
        ({'Id': 'sha256:' + 'a'*64}, ref, False), ({'Architecture': 'arm64'}, ref, False),
        ({'Os': 'windows'}, ref, False), ({'RepoDigests': []}, ref, False),
        ({'Config': {'User': '0:0'}}, None, True),
    ):
        try:
            validate_image(data | changes, expected, registry, executor)
        except ValueError:
            continue
        raise ValueError('Invalid image accepted')
    require(inspect(ref, lambda *args: json.dumps([data])) == data, 'Inspection parser')
    print('Runtime image identity, platform and digest checks: PASS')
    print('Executor user and invalid image rejection: PASS')
    if repo is not None:
        # Exercise both cache-hit and pull/build paths without a Docker daemon.
        source = sources(repo)
        executor = json.loads((repo / 'config/reference-v4/executor-config.json').read_text())['image']
        built = 'sha256:' + 'b'*64
        known = {ref: {'Id': iid, 'Os': 'linux', 'Architecture': 'amd64', 'RepoDigests': [ref]}
                 for ref, iid in RUNTIME.values()}
        for iid in (executor, built):
            known[iid] = {'Id': iid, 'Os': 'linux', 'Architecture': 'amd64', 'Config': {'User': '10001:10001'}}
        cached = set(known)
        actions = []
        def fake(*args, **kwargs):
            actions.append(args[0])
            if args[:2] == ('image', 'inspect'):
                if args[2] not in cached:
                    raise subprocess.CalledProcessError(1, args)
                return json.dumps([known[args[2]]])
            if args[0] == 'pull':
                require(args[1:3] == ('--platform', 'linux/amd64'), 'Unexpected pull platform')
                cached.add(args[-1])
                return None
            if args[0] == 'build':
                context = Path(args[-1])
                require({p.name: p.read_bytes() for p in context.iterdir()} == source, 'Build context changed')
                Path(args[args.index('--iidfile') + 1]).write_text(built)
                cached.add(built)
                return None
            raise ValueError('Unexpected command in test')
        require(local_report(repo, fake)['status'] == 'PASS' and set(actions) == {'image'}, 'Local check attempted mutation')
        actions.clear()
        cached.remove(RUNTIME['ollama'][0])
        result = prepare(repo, fake)
        require(result['executor_image_id'] == built and actions.count('pull') == 1 and actions.count('build') == 1,
                'Preparation did not reuse cached image or propagate built Executor ID')
        print('Exact source integrity, read-only inspection and mocked pull/build workflow: PASS')
    print('IMAGE PREPARATION SELFTEST: PASS')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    test = sub.add_parser('selftest')
    test.add_argument('--repo', type=Path)
    for action in ('check-local', 'prepare'):
        p = sub.add_parser(action)
        p.add_argument('--repo', type=Path, required=True)
        if action == 'prepare':
            p.add_argument('--prepare-images', action='store_true', required=True,
                           help='Explicit approval for image pulls and build')
    args = parser.parse_args()
    if args.action == 'selftest':
        selftest(args.repo)
        return
    require(args.repo.is_absolute(), 'Repository path must be absolute')
    result = local_report(args.repo) if args.action == 'check-local' else prepare(args.repo)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise SystemExit(f'FAIL: {type(error).__name__}: {error}') from None
