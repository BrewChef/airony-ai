#!/usr/bin/env python3
"""AMT-01: acquire exact reference models using a local Ollama API.
No Gateway/WebUI edits, model deletions, inference or automatic replacement.
Requires exclusive model-management access during acquisition.
"""
import argparse
import ipaddress
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

VERSION = '0.2'
CATALOG = {
    'q4': ('qwen3.8:27b', 'aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813'),
    'q8': ('qwen3.8:27b-q8_0', '8f5fb6b71ea00052cbe8545738c55ce61112c4e571cb60ca4dad00b131766039'),
    'best-effort': ('qwen4:35b-a3b-best-effort', '9f30528c1a656ce972b3c77fbfeb215c6170464c445cc746aa0aec717f0aeba4'),
    'q4-best-effort': ('qwen3.8:27b-best-effort', 'f6e80318be8bb7f96ea5ec1ac3fb684b47db1dfe41cf96f25c1330569addeb0f'),
    'q8-best-effort': ('qwen3.8:27b-q8_0-best-effort', '346ab5b34652955bd0470445698544d47b45cc1ab3ccf7734dadcb1ef13df885'),
}
DEFAULT_CHECK = ('q4', 'q8', 'best-effort')
DERIVED = {'q4-best-effort': 'q4', 'q8-best-effort': 'q8'}
Q38_PARAMS = {
    'temperature': 0.6, 'top_k': 20, 'top_p': 0.95, 'min_p': 0.0,
    'presence_penalty': 0.0, 'repeat_penalty': 1.0, 'num_ctx': 65536,
    'num_thread': 8, 'draft_num_predict': 2,
}
BASE_DIGEST = '2590105c1e3ff8b0af8a47323af2ad954b1d4d547ff93b56ec765f9967d397cd'
BASE = 'qwen4:35b-a3b'
STAGES = (
    ('qwen4:35b-a3b-64k', BASE, {'num_ctx':65536,'num_thread':8}),
    ('qwen4:35b-a3b-64k-mtp2', 'qwen4:35b-a3b-64k', {'draft_num_predict':2}),
    (CATALOG['best-effort'][0], 'qwen4:35b-a3b-64k-mtp2', {
        'num_ctx':65536,'num_thread':8,'draft_num_predict':2,'temperature':0.6,
        'top_k':20,'top_p':0.95,'min_p':0.0,'presence_penalty':0.0,'repeat_penalty':1.0}),
)

class Failure(Exception):
    pass


def require(ok, msg):
    if not ok:
        raise Failure(msg)


def digest(value):
    require(isinstance(value,str) and re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}',value), 'Invalid manifest digest')
    return value.removeprefix('sha256:')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class API:
    def __init__(self, endpoint):
        try:
            p = urllib.parse.urlsplit(endpoint)
            valid = (p.scheme=='http' and p.hostname is not None and p.port is not None
                     and p.port>0 and ipaddress.ip_address(p.hostname).is_loopback
                     and not p.username and not p.password and not p.path and not p.query and not p.fragment)
        except ValueError:
            valid = False
        require(valid, 'Expected literal loopback HTTP endpoint with explicit port')
        self.endpoint = endpoint
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path, data=None):
        require(path in ('/api/version','/api/tags','/api/pull','/api/create'), 'Unexpected API endpoint')
        body = None if data is None else json.dumps(data,allow_nan=False).encode()
        req = urllib.request.Request(self.endpoint+path, data=body, headers={'Content-Type':'application/json','Accept':'application/json'})
        try:
            with self.opener.open(req, timeout=7200 if data is not None else 30) as response:
                raw = response.read(4*1024*1024+1)
        except urllib.error.HTTPError as exc:
            raise Failure(f'{path}: HTTP {exc.code}') from None
        except (OSError, TimeoutError):
            raise Failure(f'{path}: transport failure; check local model state before retry') from None
        require(len(raw)<=4*1024*1024, 'API response too large')
        try:
            result = json.loads(raw)
        except (ValueError,UnicodeError):
            raise Failure(f'{path}: invalid JSON') from None
        require(isinstance(result,dict) and not result.get('error'), f'{path}: API error')
        return result


def tags(api):
    rows = api.request('/api/tags').get('models')
    require(isinstance(rows,list), 'Invalid model catalog')
    result = {}
    for row in rows:
        require(isinstance(row,dict), 'Invalid model record')
        name = row.get('name')
        require(isinstance(name,str) and name and name not in result, 'Invalid or duplicate model name')
        result[name] = digest(row.get('digest'))
    return result


def inspect(api, selected):
    catalog = tags(api)
    report = {}
    for key in selected:
        name, expected = CATALOG[key]
        actual = catalog.get(name)
        report[key] = {'model':name,'expected_digest':expected,'actual_digest':actual,
                       'status':'MISSING' if actual is None else 'PASS' if actual==expected else 'MISMATCH'}
    return report


def verify_existing(current, name, expected):
    require(not any(k != name and k.casefold() == name.casefold() for k in current),
            f'{name}: conflicting spelling in local catalog')
    if name not in current:
        return False
    require(current[name] == expected, f'{name}: existing manifest differs; no replacement authorized')
    return True


def acquisition_plan(current, selected):
    """Validate the whole request before writing. A shared base is pulled only once."""
    plan = []
    scheduled = set()

    def pull(name, expected):
        if not verify_existing(current, name, expected) and name not in scheduled:
            plan.append(('/api/pull', {'model': name, 'stream': False}, expected))
            scheduled.add(name)

    for key in dict.fromkeys(selected):
        require(key in CATALOG, 'Unknown model selection')
        name, expected = CATALOG[key]
        if verify_existing(current, name, expected):
            continue
        if key in DERIVED:
            parent, parent_digest = CATALOG[DERIVED[key]]
            pull(parent, parent_digest)
            stages = [(name, parent, Q38_PARAMS)]
        elif key == 'best-effort':
            pull(BASE, BASE_DIGEST)
            stages = STAGES
        else:
            pull(name, expected)
            continue
        for target, parent, params in stages:
            require(not any(k.casefold() == target.casefold() for k in current)
                    and target not in scheduled,
                    f'{target}: occupied reconstruction name; manual review required')
            plan.append(('/api/create', {'model': target, 'from': parent,
                         'parameters': dict(params), 'stream': False},
                         expected if target == name else None))
            scheduled.add(target)
    return plan


def acquire(api, selected):
    current = tags(api)
    plan = acquisition_plan(current, selected)
    for path, payload, expected in plan:
        name = payload['model']
        require(tags(api) == current, 'Model catalog changed before operation')
        require(name not in current, f'{name}: refusing replacement')
        if path == '/api/create':
            require(payload['from'] in current, 'Missing reconstruction parent')
        print(f'{path}: {name}', file=sys.stderr, flush=True)
        require(api.request(path, payload).get('status') == 'success',
                f'{name}: operation not confirmed')
        after = tags(api)
        require(name in after and after == {**current, name: after[name]},
                'Unexpected catalog change during acquisition')
        if expected is not None:
            require(after[name] == expected,
                    f'{name}: acquired manifest differs; left in place for review')
        current = after
    result = inspect(api, selected)
    require(all(x['status'] == 'PASS' for x in result.values()), 'Final model identity verification failed')
    require(tags(api) == current, 'Model catalog changed during final verification')
    return result


GAMMA_FILE = 'Qwen4-35B-A3B-Q4-code-IQ4_XS.gguf'
GAMMA_SIZE = 29957395712
GAMMA_WEIGHT = '5999d24662c7a749dd1bea2f5be1befbb5623ade889a5b9dada0ed645db940e1'


def gamma_upload(port, source):
    """Stream one already verified file to the checked loopback service."""
    import http.client
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=7200, blocksize=1024*1024)
    try:
        conn.request('POST', '/api/blobs/sha256:' + GAMMA_WEIGHT, source, {
            'Content-Type':'application/octet-stream', 'Content-Length':str(GAMMA_SIZE)})
        reply = conn.getresponse()
        require(reply.status in (200,201), 'Gamma blob upload failed. Inspect storage before retry.')
    except (OSError,http.client.HTTPException) as exc:
        raise Failure('Gamma upload interrupted. Inspect storage before retry.') from exc
    finally:
        conn.close()


def gamma_source(path):
    import hashlib, os, stat
    require(path.is_absolute() and path.name==GAMMA_FILE and path.resolve(strict=True)==path,
            'Use an absolute regular Gamma GGUF path without symlinks')
    require(path.is_file(), 'Expected a regular Gamma GGUF')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    f = os.fdopen(fd, 'rb')
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_size==GAMMA_SIZE,'Wrong Gamma file type or size')
        print('Checking local Gamma GGUF SHA256 ...',flush=True)
        h = hashlib.sha256()
        for chunk in iter(lambda:f.read(4*1024*1024),b''):
            h.update(chunk)
        require(h.hexdigest()==GAMMA_WEIGHT,'Local Gamma SHA256 mismatch')
        f.seek(0)
        return f
    except BaseException:
        f.close()
        raise


def gamma_import(api, port, path, name, manifest, inside, selected, download, *, apply=False):
    """Called only from verified finish. Exclusive access, no delete or replace step."""
    require(apply is True and type(port) is int and 0<port<65536 and
            api.endpoint=='http://127.0.0.1:'+str(port),'Explicit apply and local endpoint required')
    require(name==GAMMA_FILE[:-5]+':latest' and digest(manifest)==manifest,'Gamma identity mismatch')
    before = tags(api)
    # Detect alternate spellings even if a catalog omits the implicit latest tag.
    for key in before:
        short = key.casefold().removesuffix(':latest')
        if short.split('/')[-1]==name.casefold().removesuffix(':latest'):
            require(key==name,'Gamma name collision. Inspect the local catalog.')
    exists = verify_existing(before,name,manifest)
    plan = acquisition_plan(before,selected)
    require(download or not plan,'Selected PyTools models are missing. Review --download.')
    def stable():
        require(tags(api)==before,'Catalog changed during Gamma preparation')
    def check_blob(sha):
        path = '/root/.ollama/models/blobs/sha256-'+sha
        require(inside('sha256sum',path).split()[:1]==[sha],'Gamma stored SHA256 mismatch')
        return path
    with gamma_source(path) as stream:
        if not exists:
            df = inside('df','-Pk','/root/.ollama').splitlines()[-1].split()
            require(len(df)>=6 and df[-3].isdigit() and int(df[-3])*1024>GAMMA_SIZE,
                    'Check free disk space on Ollama volume')
            stable()
            print('Uploading verified Gamma GGUF to local Ollama ...',flush=True)
            gamma_upload(port,stream)
    print('Verifying stored Gamma weight ...',flush=True)
    check_blob(GAMMA_WEIGHT)
    stable()
    if not exists:
        payload = {'model':name,'files':{GAMMA_FILE:'sha256:'+GAMMA_WEIGHT},'stream':False}
        require(api.request('/api/create',payload).get('status')=='success','Gamma create not confirmed')
    expected = {**before,name:manifest}
    require(tags(api)==expected,'Gamma catalog or manifest mismatch. Inspect without replacing.')
    manifest_path = check_blob(manifest)
    raw = inside('head','-c','4194304',manifest_path)
    doc = json.loads(raw)
    layers = doc.get('layers') if isinstance(doc,dict) else None
    require(isinstance(layers,list) and all(isinstance(x,dict) for x in layers),'Invalid Gamma manifest')
    weights = [(x.get('digest'),x.get('size')) for x in layers
               if x.get('mediaType')=='application/vnd.ollama.image.model']
    require(weights==[('sha256:'+GAMMA_WEIGHT,GAMMA_SIZE)],'Unexpected Gamma weight reference')
    require(tags(api)==expected,'Catalog changed during Gamma verification')
    print('Gamma manifest and weight verified:', 'reused' if exists else 'created',flush=True)


def selftest():
    class Fake:
        def __init__(self,models=None):
            self.models = dict(models or {})
            self.writes = []
        def request(self,path,data=None):
            if path=='/api/tags':
                return {'models':[{'name':k,'digest':v} for k,v in self.models.items()]}
            self.writes.append((path,data))
            name = data['model']
            self.models[name] = BASE_DIGEST if name == BASE else dict(CATALOG.values()).get(name,'a'*64)
            return {'status':'success'}
    def rejects(fn):
        try:
            fn()
        except Failure:
            return
        raise AssertionError('Expected refusal')
    f=Fake({'unrelated:latest':'b'*64})
    assert inspect(f,['q4'])['q4']['status']=='MISSING' and not f.writes
    assert acquire(f,['q4','q8'])['q8']['status']=='PASS'
    assert f.models['unrelated:latest']=='b'*64 and len(f.writes)==2
    acquire(f,['q4','q8'])
    assert len(f.writes)==2
    print('Catalog inspection, exact reference acquisition and idempotent reuse: PASS')
    bad=Fake({CATALOG['q8'][0]:'c'*64})
    rejects(lambda:acquire(bad,['q4','q8']))
    assert not bad.writes
    f=Fake()
    assert acquire(f,['best-effort'])['best-effort']['status']=='PASS'
    assert len(f.writes)==4 and f.writes[0]==('/api/pull',{'model':BASE,'stream':False})
    for (path,payload),(target,parent,params) in zip(f.writes[1:],STAGES):
        assert path=='/api/create' and payload=={'model':target,'from':parent,'parameters':params,'stream':False}
    acquire(f,['best-effort'])
    assert len(f.writes)==4
    incomplete=Fake({STAGES[0][0]:'a'*64})
    rejects(lambda:acquire(incomplete,['best-effort']))
    assert not incomplete.writes
    class Wrong(Fake):
        def request(self,path,data=None):
            result=super().request(path,data)
            if data: self.models[data['model']]='d'*64
            return result
    wrong=Wrong()
    rejects(lambda:acquire(wrong,['q4','q8']))
    assert len(wrong.writes)==1 and CATALOG['q4'][0] in wrong.models
    print('Original Qwen4 reconstruction sequence, mismatch and partial-state refusal: PASS')
    for key, base in DERIVED.items():
        parent, identity = CATALOG[base]
        target, expected = CATALOG[key]
        f = Fake()
        acquire(f, [key, base])
        assert f.writes == [
            ('/api/pull', {'model': parent, 'stream': False}),
            ('/api/create', {'model': target, 'from': parent,
                             'parameters': Q38_PARAMS, 'stream': False})]
        assert f.models == {parent: identity, target: expected}
        acquire(f, [base, key])
        assert len(f.writes) == 2
        f = Fake({parent: identity})
        acquire(f, [key])
        assert len(f.writes) == 1 and f.writes[0][0] == '/api/create'
        other = 'q8' if base == 'q4' else 'q4'
        for existing in ({parent: 'c'*64}, {target: 'c'*64}, {target.upper(): expected}):
            f = Fake(existing)
            rejects(lambda: acquire(f, [other, key]))
            assert not f.writes
        f = Wrong()
        rejects(lambda: acquire(f, [key]))
        assert len(f.writes) == 1 and target not in f.models
        f = Wrong({parent: identity})
        rejects(lambda: acquire(f, [key]))
        assert len(f.writes) == 1 and f.models[parent] == identity
    f = Fake({BASE: 'b'*64})
    rejects(lambda: acquire(f, ['q4', 'best-effort']))
    assert not f.writes
    f = Wrong()
    rejects(lambda: acquire(f, ['best-effort']))
    assert len(f.writes) == 1 and BASE in f.models
    class Drift(Fake):
        def request(self, path, data=None):
            result = super().request(path, data)
            if data:
                self.models['unexpected:latest'] = 'f'*64
            return result
    f = Drift()
    rejects(lambda: acquire(f, ['q4-best-effort']))
    assert len(f.writes) == 1
    f = Fake()
    acquire(f, list(CATALOG))
    assert len(f.writes) == 8
    acquire(f, list(reversed(CATALOG)))
    assert len(f.writes) == 8
    print('Qwen3.8 Q4/Q8 recipes, source pins, conflicts, drift and reuse: PASS')
    for endpoint in ('http://192.168.1.1:11434','https://127.0.0.1:11434','http://127.0.0.1:11434/x','http://127.0.0.1:0','http://user@127.0.0.1:11434'):
        rejects(lambda:API(endpoint))
    API('http://127.0.0.1:11434')
    rejects(lambda:digest('a'*12))
    print('Loopback endpoint restriction and full SHA256 requirement: PASS')
    print('MODEL ACQUISITION SELFTEST: PASS (mocked API; no downloads or live requests)')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('catalog','check-local','acquire','selftest'))
    parser.add_argument('--endpoint',default='http://127.0.0.1:11434')
    parser.add_argument('--models',nargs='+',choices=tuple(CATALOG))
    parser.add_argument('--apply',action='store_true',help='Explicitly authorize model acquisition')
    args=parser.parse_args()
    try:
        if args.command=='selftest':
            selftest(); return 0
        defaults = {'acquire': ('q4',), 'check-local': DEFAULT_CHECK, 'catalog': CATALOG}
        selected = list(dict.fromkeys(args.models or defaults[args.command]))
        if args.command=='catalog':
            models = {k: {'model': CATALOG[k][0], 'digest': CATALOG[k][1]} for k in selected}
            for key in selected:
                if key in DERIVED:
                    parent, identity = CATALOG[DERIVED[key]]
                    models[key].update(source=parent, source_digest=identity, parameters=Q38_PARAMS)
                if key == 'best-effort':
                    models[key].update(source=BASE, source_digest=BASE_DIGEST)
            print(json.dumps({'version': VERSION, 'models': models,
                              'best_effort_stages': STAGES if 'best-effort' in models else []}, indent=2))
            return 0
        if args.command=='acquire':
            require(args.apply,'Acquisition requires explicit --apply')
        api=API(args.endpoint)
        version=api.request('/api/version').get('version')
        require(isinstance(version,str) and version,'Invalid Ollama version response')
        result=acquire(api,selected) if args.command=='acquire' else inspect(api,selected)
        ok=all(x['status']=='PASS' for x in result.values())
        print(json.dumps({'version':VERSION,'ollama_version':version,'status':'PASS' if ok else 'REVIEW REQUIRED','models':result},indent=2))
        return 0 if ok else 2
    except Failure as exc:
        print('FAIL:',exc,file=sys.stderr); return 1

if __name__=='__main__':
    raise SystemExit(main())
