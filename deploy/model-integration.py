#!/usr/bin/env python3
"""AMT: inspect installed Ollama models and plan additive PyTools registration.
Read-only. No inference, model creation, downloads, config writes or restarts.
Declared tool support is a prerequisite, not proof of functional compatibility.
"""
import argparse
import copy
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

VERSION = '0.1'
V4_REFERENCE = {
    'qwen3.8:27b': ('qwen3.8-q4-pytools', 'default', 'aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813'),
    'qwen3.8:27b-q8_0': ('qwen3.8-q8-pytools', 'default', '8f5fb6b71ea00052cbe8545738c55ce61112c4e571cb60ca4dad00b131766039'),
    'qwen4:35b-a3b-best-effort': ('qwen4-best-effort-pytools', 'high', '9f30528c1a656ce972b3c77fbfeb215c6170464c445cc746aa0aec717f0aeba4'),
}


REFERENCE = {**V4_REFERENCE,
    'qwen3.8:27b-best-effort': ('qwen3.8-q4-best-effort-pytools', 'medium', 'f6e80318be8bb7f96ea5ec1ac3fb684b47db1dfe41cf96f25c1330569addeb0f'),
    'qwen3.8:27b-q8_0-best-effort': ('qwen3.8-q8-best-effort-pytools', 'medium', '346ab5b34652955bd0470445698544d47b45cc1ab3ccf7734dadcb1ef13df885'),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class API:
    def __init__(self, endpoint):
        p = urllib.parse.urlsplit(endpoint)
        require(p.scheme == 'http' and p.hostname is not None and p.port is not None
                and p.port > 0 and ipaddress.IPv4Address(p.hostname).is_loopback
                and p.username is None and p.password is None and not p.path
                and not p.query and not p.fragment, 'Expected literal IPv4 loopback endpoint with port')
        self.endpoint = endpoint
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path, payload=None):
        require((path in ('/api/version', '/api/tags') and payload is None) or
                (path == '/api/show' and isinstance(payload, dict) and set(payload) == {'model'}),
                'Only read-only Ollama operations permitted')
        req = urllib.request.Request(self.endpoint + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
        try:
            with self.opener.open(req, timeout=45) as response:
                raw = response.read(16*1024*1024+1)
        except urllib.error.HTTPError as exc:
            raise ValueError(f'{path}: HTTP {exc.code}') from None
        except OSError:
            raise ValueError(f'{path}: transport failure') from None
        require(len(raw) <= 16*1024*1024, 'Response exceeds limit')
        result = json.loads(raw)
        require(isinstance(result, dict) and not result.get('error'), f'{path}: invalid API response')
        return result


def valid_name(name):
    return isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}', name) is not None


def digest(value):
    require(isinstance(value, str), 'Missing model digest')
    value = value.removeprefix('sha256:')
    require(re.fullmatch(r'[0-9a-f]{64}', value) is not None, 'Expected full SHA256 model digest')
    return value


def catalog(api):
    rows = api.request('/api/tags').get('models')
    require(isinstance(rows, list), 'Invalid Ollama catalog')
    result = {}
    for row in rows:
        require(isinstance(row, dict), 'Invalid model record')
        name = row.get('name')
        require(valid_name(name) and name not in result, 'Invalid or duplicate model name')
        result[name] = digest(row.get('digest'))
    return result


def model_options(name):
    return {'num_ctx': 65536} if name == 'qwen3.8:27b' else {}


def inspect(api, requested):
    require(valid_name(requested), 'Invalid model name')
    before = catalog(api)
    name = requested
    if name not in before and ':' not in name.rsplit('/', 1)[-1]:
        name += ':latest'
    require(name in before, 'Model not installed; acquire it separately')
    identity = before[name]
    show = api.request('/api/show', {'model': name})
    caps = show.get('capabilities')
    require(isinstance(caps, list) and all(isinstance(v, str) for v in caps),
            'Ollama did not provide a usable capability list; compatibility not established')
    require('tools' in caps, 'Model does not advertise tool calling; integration refused')
    require(catalog(api).get(name) == identity, 'Model identity changed during inspection')
    ref = REFERENCE.get(name)
    if ref:
        require(identity == ref[2], 'Named reference model identity differs; review required')
        alias, think = ref[:2]
    else:
        slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:80].rstrip('-')
        alias = f'airony-{slug}-{hashlib.sha256(name.encode()).hexdigest()[:12]}-pytools'
        think = 'default'
    return {'model': name, 'digest': identity, 'alias': alias,
            'capabilities': sorted(set(caps)), 'entry': {'model': name, 'think': think, 'options': model_options(name)},
            'classification': 'REFERENCE_IDENTITY' if ref else 'UNVALIDATED_TOOL_CAPABLE',
            'functional_validation': 'REQUIRED'}


def model_map(config):
    require(isinstance(config, dict) and isinstance(config.get('models'), dict), 'Missing model registry')
    for alias, entry in config['models'].items():
        require(valid_name(alias) and isinstance(entry, dict) and valid_name(entry.get('model')),
                'Invalid existing model registry')
    return config['models']


def plan_registration(backend, gateway, selected):
    b, g = model_map(backend), model_map(gateway)
    require(b == g, 'Backend and Gateway model registries disagree')
    alias, entry = selected['alias'], selected['entry']
    require(valid_name(alias) and valid_name(selected['model']) and entry['model'] == selected['model'],
            'Invalid planned registration')
    require(alias not in b or b[alias] == entry, 'Alias already exists with different settings; no overwrite')
    require(not any(a != alias and v['model'] == selected['model'] for a,v in b.items()),
            'Model already registered under another alias; review required')
    new_b, new_g = copy.deepcopy(backend), copy.deepcopy(gateway)
    new_b['models'][alias] = copy.deepcopy(entry)
    new_g['models'][alias] = copy.deepcopy(entry)
    return new_b, new_g, alias not in b


def read_reference(repo):
    # This mode deliberately uses versioned fixtures, not production configuration.
    root = repo / 'config/reference-v4'
    return tuple(json.loads((root/n).read_text()) for n in
                 ('backend-config.json', 'gateway-config.reference.json'))


def check_reference(api, repo):
    version = api.request('/api/version').get('version')
    require(version == '0.40.21', 'Unexpected reference Ollama version')
    b, g = read_reference(repo)
    require(model_map(b) == model_map(g), 'Reference registry mismatch')
    # Compare effective settings after checking the unmodified historical fixtures.
    for config in (b, g):
        q4 = config['models']['qwen3.8-q4-pytools']
        require(q4 == {'model': 'qwen3.8:27b', 'think': 'default', 'options': {}},
                'Unexpected Q4 reference fixture')
        q4['options'] = model_options(q4['model'])
    rows = []
    for name in V4_REFERENCE:
        selected = inspect(api, name)
        new_b, new_g, changed = plan_registration(b, g, selected)
        require(not changed and new_b == b and new_g == g, 'Reference alias does not match')
        rows.append(selected)
    return {'version': VERSION, 'ollama_version': version, 'status': 'PASS',
            'scope': 'installed model identity and declared tools, versioned reference registry',
            'models': rows, 'runtime_changes': 'NONE', 'functional_validation': 'NOT PERFORMED'}


def reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError('Expected rejection')


def selftest():
    class Fake:
        def __init__(self):
            self.rows = {name: v[2] for name, v in REFERENCE.items()}
            self.rows['local/example:latest'] = 'a'*64
            self.caps = ['completion', 'tools']
        def request(self, path, payload=None):
            if path == '/api/tags':
                return {'models': [{'name': k, 'digest': v} for k,v in self.rows.items()]}
            assert path == '/api/show' and payload['model'] in self.rows
            return {'capabilities': self.caps}
    api = Fake()
    entries = {v[0]: {'model': n, 'think': v[1], 'options': model_options(n)} for n,v in REFERENCE.items()}
    b = {'allowed_peer_uid': 1234, 'models': copy.deepcopy(entries)}
    g = {'allowed_clients': ['172.30.42.2'], 'models': copy.deepcopy(entries)}
    snapshot = copy.deepcopy((b,g))
    for name in REFERENCE:
        s = inspect(api,name)
        assert s['entry']['options'] == ({'num_ctx': 65536} if name == 'qwen3.8:27b' else {})
        assert plan_registration(b,g,s) == (b,g,False)
    for name in REFERENCE.keys() - V4_REFERENCE.keys():
        assert inspect(api,name)['entry']['think'] == 'medium'
        prior = api.rows[name]
        api.rows[name] = '0'*64
        reject(lambda: inspect(api,name))
        api.rows[name] = prior
    s = inspect(api,'local/example')
    assert s == inspect(api,'local/example:latest')
    nb,ng,changed = plan_registration(b,g,s)
    assert changed and nb['models']==ng['models'] and nb['allowed_peer_uid']==1234
    assert ng['allowed_clients']==g['allowed_clients'] and (b,g)==snapshot
    assert all(nb['models'][k]==v for k,v in entries.items())
    assert plan_registration(nb,ng,s)==(nb,ng,False)
    print('Exact reference identities, generic alias, additive registration and idempotency: PASS')
    conflict = copy.deepcopy(nb); conflict['models'][s['alias']]['think']='high'
    reject(lambda: plan_registration(conflict,ng,s))
    conflict_g=copy.deepcopy(ng); conflict_g['models'][s['alias']]['think']='high'
    reject(lambda: plan_registration(conflict,conflict_g,s))
    duplicate_b, duplicate_g=copy.deepcopy(b),copy.deepcopy(g)
    for c in (duplicate_b,duplicate_g): c['models']['other-pytools']=s['entry']
    reject(lambda: plan_registration(duplicate_b,duplicate_g,s))
    api.caps=['completion']; reject(lambda: inspect(api,'local/example'))
    api.caps=None; reject(lambda: inspect(api,'local/example'))
    api.caps=['tools']; reject(lambda: inspect(api,'missing:latest'))
    api.rows['qwen3.8:27b']='b'*64; reject(lambda: inspect(api,'qwen3.8:27b'))
    api.rows['local/example:latest']='short'; reject(lambda: inspect(api,'local/example'))
    reject(lambda: API('http://192.0.2.1:11434'))
    reject(lambda: API('http://127.0.0.1:11434/other'))
    print('Registry drift, alias collisions, missing tools, missing models, digest mismatch and endpoint refusal: PASS')
    print('MODEL INTEGRATION PLAN SELFTEST: PASS (mocked API; no configuration changes)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command', required=True)
    sub.add_parser('selftest')
    for command in ('inspect','check-reference'):
        s=sub.add_parser(command); s.add_argument('--endpoint',default='http://127.0.0.1:11434')
        if command=='inspect': s.add_argument('model')
        else: s.add_argument('--repo',type=Path,required=True)
    args=p.parse_args()
    try:
        if args.command=='selftest': selftest(); return 0
        api=API(args.endpoint)
        data=inspect(api,args.model) if args.command=='inspect' else check_reference(api,args.repo)
        print(json.dumps(data,indent=2)); return 0
    except (ValueError,OSError,KeyError,TypeError) as exc:
        print('FAIL: '+str(exc),file=sys.stderr); return 1


if __name__=='__main__':
    raise SystemExit(main())
