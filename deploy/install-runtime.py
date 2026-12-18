#!/usr/bin/env python3
"""Airony fresh Docker runtime installation; never starts services or downloads models."""
import argparse
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import stat
import subprocess
import tempfile
import types

VERSION = '0.1'
MODULES = {
    'preflight': ('preflight.py', '40f7d8d02649e64ae29217d535b30f644b5ee58a25b4330253ed84b7ea5be920'),
    'images': ('prepare-images.py', 'b471db879638f75a7e253d1e2e2d51b07092d8519f112a15594177d10cbf17f1'),
    'planner': ('plan-deployment.py', '0a8cbc5dbe6e53ce2b79df2db76096f20a594648f8389b3a4692927e76a6f8e5'),
    'assembly': ('assemble-runtime.py', '8cfc3844708e1437443a3d40bb2b6979b00d61efff489b60261f3db22718e23d'),
}
KEY = 'etc/airony/api.key'
NEW_ROOTS = ('opt/airony', 'etc/airony')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def load_modules(repo):
    result = {}
    for name, (filename, expected) in MODULES.items():
        path = repo / 'deploy' / filename
        require(path.is_file() and not path.is_symlink(), f'Unsafe module: {filename}')
        raw = path.read_bytes()
        require(digest(raw) == expected, f'Module integrity failure: {filename}')
        module = types.ModuleType('airony_' + name)
        module.__file__ = str(path)
        exec(compile(raw, str(path), 'exec'), module.__dict__)
        result[name] = module
    return result


def safe_directory(path):
    # Refuse symlinks anywhere in destination ancestry.
    for item in (path, *path.parents):
        require(stat.S_ISDIR(item.lstat().st_mode), f'Unsafe directory: {item}')


def expected_destinations(assembly):
    return {assembly.source_destination(n) for n in assembly.SOURCES} | set(assembly.PLAN_MAP.values())


def check_destinations(root, names):
    safe_directory(root)
    for name in NEW_ROOTS:
        dest = root / name
        safe_directory(dest.parent)
        require(not os.path.lexists(dest), f'Existing deployment path: {dest}')
    for name in (*sorted(names), KEY):
        require(not os.path.lexists(root / name), f'Existing destination: {name}')
        if not name.startswith(('opt/airony/', 'etc/airony/')):
            safe_directory((root / name).parent)


def set_directory(path, mode, uid, gid):
    path.mkdir(mode=mode, exist_ok=False)
    os.chown(path, uid, gid)
    path.chmod(mode)


def write_new(path, raw, mode, uid, gid):
    safe_directory(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(raw)
        f.flush()
        os.fchown(f.fileno(), uid, gid)
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == uid and s.st_gid == gid
            and stat.S_IMODE(s.st_mode) == mode and path.read_bytes() == raw,
            f'Installed file verification failed: {path.name}')


def install_files(root, files, allowed, *, uid, gid, gateway_gid):
    # Only the fixed destination map of the verified assembly is accepted.
    require(set(files) == allowed and KEY not in files, 'Unexpected install inventory')
    require(len(files) == 19, 'Unexpected file count')
    require(all(not Path(n).is_absolute() and '..' not in Path(n).parts for n in files), 'Unsafe destination')
    check_destinations(root, allowed)
    set_directory(root / 'opt/airony', 0o755, uid, gid)
    set_directory(root / 'etc/airony', 0o750, uid, gateway_gid)
    for name, raw in sorted(files.items()):
        dest = root / name
        if name.startswith('opt/airony/'):
            for parent in reversed(dest.parent.parents):
                if parent.is_relative_to(root / 'opt/airony') and not parent.exists():
                    set_directory(parent, 0o755, uid, gid)
            if not dest.parent.exists():
                set_directory(dest.parent, 0o755, uid, gid)
        sensitive = name == 'etc/airony/gateway-config.json'
        write_new(dest, raw, 0o640 if sensitive else 0o644, uid, gateway_gid if sensitive else gid)
    # Fresh independent credential. Never printed or returned.
    write_new(root / KEY, (secrets.token_hex(32) + '\n').encode(), 0o640, uid, gateway_gid)
    return len(files) + 1


def command(*args):
    subprocess.run(args, check=True, timeout=120)


def allocate_accounts():
    for name in ('airony-ipc', 'airony-backend', 'airony-gateway'):
        command('/usr/sbin/groupadd', '--system', name)
    for name, extra in (('airony-backend', 'docker,airony-ipc'), ('airony-gateway', 'airony-ipc')):
        command('/usr/sbin/useradd', '--system', '--gid', name, '--groups', extra,
                '--no-create-home', '--home-dir', '/nonexistent', '--shell', '/usr/sbin/nologin', name)
    b, g = (pwd.getpwnam(n) for n in ('airony-backend', 'airony-gateway'))
    require(b.pw_uid > 0 and g.pw_uid > 0 and b.pw_uid != g.pw_uid, 'Invalid service UID')
    for account, expected in ((b, {'docker', 'airony-ipc', 'airony-backend'}),
                              (g, {'airony-ipc', 'airony-gateway'})):
        actual = {grp.getgrgid(x).gr_name for x in os.getgrouplist(account.pw_name, account.pw_gid)}
        require(actual == expected and account.pw_shell == '/usr/sbin/nologin', 'Service account mismatch')
    return g.pw_uid, g.pw_gid


def preflight(module, args):
    result = module.evaluate(module.collect(args.gpu), subnet=args.subnet, bind=args.webui_bind,
                             ports=(args.webui_port, args.ollama_port, args.gateway_port), gpu=args.gpu)
    print(json.dumps(result, indent=2), flush=True)
    require(result['status'] == 'PASS', 'Fresh installation preflight blocked')


def verify_reference(repo, m):
    # Before mutation, validate all runtime source bytes, the reference image
    # build inputs and the complete reference configuration using the existing modules.
    for name, expected in m['assembly'].SOURCES.items():
        require(digest(m['assembly'].read_regular(repo / name)) == expected, f'Source mismatch: {name}')
    m['images'].sources(repo)
    for directory in (repo / 'config/reference-v4', repo / 'deploy'):
        subprocess.run(['/usr/bin/sha256sum', '--strict', '--check', 'SHA256SUMS'], cwd=directory, check=True)


def build_files(repo, m, args, gateway_uid, executor_id, work):
    p = m['planner']
    a = m['assembly']
    bundle = p.generate(repo, subnet=args.subnet, gateway_uid=gateway_uid, executor_image_id=executor_id,
                        gpu=args.gpu, webui_bind=args.webui_bind, webui_port=args.webui_port,
                        ollama_port=args.ollama_port, gateway_port=args.gateway_port, models=tuple(args.model or ['q4']))
    plan = work / 'plan'
    p.write_bundle(plan, bundle)
    p.compose_check(plan, bundle)
    # Reuse the assembler's semantic verification, not arbitrary manifest paths.
    return a.content(repo, plan, p)


def apply(args, m):
    require(os.geteuid() == 0 and args.install, 'Explicit --install and root required')
    os.umask(0o077)
    # Only trusted, locally reviewed repository code should be executed as root.
    # All changes are fresh-only; failures leave evidence/state for manual review.
    verify_reference(args.repo, m)
    preflight(m['preflight'], args)
    allowed = expected_destinations(m['assembly'])
    check_destinations(Path('/'), allowed)
    # Validate caller configuration before mutating images or accounts.
    m['planner'].generate(args.repo, subnet=args.subnet, gateway_uid=1234,
                         executor_image_id='sha256:'+'a'*64, gpu=args.gpu,
                         webui_bind=args.webui_bind, webui_port=args.webui_port,
                         ollama_port=args.ollama_port, gateway_port=args.gateway_port,
                         models=tuple(args.model or ['q4']))
    images = m['images'].prepare(args.repo)
    preflight(m['preflight'], args)
    check_destinations(Path('/'), allowed)
    gateway_uid, gateway_gid = allocate_accounts()
    with tempfile.TemporaryDirectory(prefix='airony-install-') as temp:
        files = build_files(args.repo, m, args, gateway_uid, images['executor_image_id'], Path(temp))
        count = install_files(Path('/'), files, allowed, uid=0, gid=0, gateway_gid=gateway_gid)
    print(json.dumps({'version': VERSION, 'status': 'FILES_INSTALLED_NOT_STARTED', 'installed_files': count,
                      'gateway_uid': gateway_uid, 'executor_image_id': images['executor_image_id'],
                      'pending': ['systemd daemon reload and tmpfiles', 'firewall and network',
                                  'container and service startup', 'WebUI registration', 'models and runtime validation']}, indent=2))


def selftest(repo=None):
    # No root operations, account creation, Docker pulls or service changes.
    uid, gid = os.getuid(), os.getgid()
    allowed = {'opt/airony/backend/file'+str(n)+'.py' for n in range(16)} | {
        'etc/airony/gateway-config.json', 'etc/systemd/system/airony-backend.service', 'etc/tmpfiles.d/airony.conf'}
    files = {name: ('fixture '+name).encode() for name in allowed}
    if repo is not None:
        m = load_modules(repo)
        verify_reference(repo, m)
        p, a = m['planner'], m['assembly']
        with tempfile.TemporaryDirectory() as temp:
            plan = Path(temp)/'plan'
            p.write_bundle(plan, p.generate(repo, subnet='172.30.42.0/24', gateway_uid=1234,
                                           executor_image_id='sha256:'+'a'*64))
            files = a.content(repo, plan, p)
            allowed = expected_destinations(a)
        print('Verified existing modules and exact runtime assembly: PASS')
    def fixture(root):
        for directory in ('opt', 'etc/systemd/system', 'etc/tmpfiles.d'):
            (root/directory).mkdir(parents=True)
    def reject(fn):
        try:
            fn()
        except (ValueError, OSError):
            return
        raise ValueError('Unsafe operation accepted')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        fixture(root)
        kwargs = dict(uid=uid, gid=gid, gateway_gid=gid)
        reject(lambda: install_files(root, files | {'etc/passwd': b'bad'}, allowed, **kwargs))
        require(not (root/'opt/airony').exists(), 'Unexpected mutation')
        require(install_files(root, files, allowed, **kwargs) == 20, 'File count')
        original = (root/KEY).read_bytes()
        require(len(original.strip()) == 64 and stat.S_IMODE((root/KEY).stat().st_mode) == 0o640, 'Key mode')
        require(stat.S_IMODE((root/'etc/airony').stat().st_mode) == 0o750, 'Directory mode')
        reject(lambda: install_files(root, files, allowed, **kwargs))
        require((root/KEY).read_bytes() == original, 'Key overwritten')
        print('Fresh installation structure, modes, new key and overwrite refusal: PASS')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        fixture(root)
        (root/'opt/airony').symlink_to(root/'missing')
        reject(lambda: install_files(root, files, allowed, **kwargs))
        require(not (root/'etc/airony').exists(), 'Partial mutation on symlink refusal')
    print('Unexpected path and symlink rejection: PASS')
    print('RUNTIME INSTALLATION SELFTEST: PASS')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    t = sub.add_parser('selftest')
    t.add_argument('--repo', type=Path)
    a = sub.add_parser('apply')
    a.add_argument('--repo', type=Path, required=True)
    a.add_argument('--install', action='store_true', required=True)
    a.add_argument('--subnet', required=True)
    a.add_argument('--webui-bind', default='127.0.0.1')
    a.add_argument('--webui-port', type=int, default=3000)
    a.add_argument('--ollama-port', type=int, default=11434)
    a.add_argument('--gateway-port', type=int, default=8090)
    a.add_argument('--gpu', choices=('cpu','nvidia'), default='cpu')
    a.add_argument('--model', choices=('q4','q8','qwen4','q4-best-effort','q8-best-effort'), action='append')
    args = p.parse_args()
    if args.action == 'selftest':
        selftest(args.repo)
    else:
        require(args.repo.is_absolute(), 'Repository path must be absolute')
        require(os.geteuid() == 0, 'Root required')
        apply(args, load_modules(args.repo))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'FAIL: {type(exc).__name__}: {exc}') from None
