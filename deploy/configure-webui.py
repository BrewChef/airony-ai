#!/usr/bin/env python3
"""AIT: configure local Open WebUI 0.14.0 through its authenticated API.
No direct database writes, no model downloads, no automatic profile replacement.
Use only in a single-administrator configuration window.
"""
import argparse
import copy
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import types
import urllib.error
import urllib.parse
import urllib.request
import warnings

VERSION = '0.2'
ACTIVATOR_HASH = 'a130af2058104800a04c7f90f3bcecc22637609381722f18327eb5bcd32f0af7'
FIELDS = ('ENABLE_OPENAI_API', 'OPENAI_API_BASE_URLS', 'OPENAI_API_KEYS', 'OPENAI_API_CONFIGS')
TOOL_NAMES = ('memory','notes','skills','time','chats','knowledge','automations','tools',
              'calendar','code_interpreter','users','user_input','todos')
CAPS = {k: True for k in ('file_context','vision','file_upload','web_search','image_generation',
                         'video_generation','code_interpreter','terminal','citations','status_updates','memory')}
CAPS['builtin_tools'] = False
DIRECT_QWEN = {'num_ctx':32768,'keep_alive':'30m','temperature':1,'max_tokens':16384,
               'top_k':20,'top_p':0.95,'min_p':0,'presence_penalty':0,'repeat_penalty':1,
               'think':True,'num_thread':8,'num_batch':512}
DIRECT_REFERENCE = {'qwen3.8:27b','qwen3.8:27b-q8_0'}


class ValidationError(ValueError):
    pass


def require(ok, msg):
    if not ok:
        raise ValidationError(msg)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ApiError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__('HTTP request failed: '+str(status))


class Api:
    def __init__(self, base):
        parsed = urllib.parse.urlsplit(base)
        require(parsed.scheme=='http' and parsed.hostname is not None and parsed.port is not None
                and not parsed.username and not parsed.password and not parsed.path and not parsed.query
                and not parsed.fragment, 'Expected local HTTP endpoint')
        addr = ipaddress.IPv4Address(parsed.hostname)
        require(not addr.is_unspecified and not addr.is_multicast, 'Invalid local endpoint')
        self.base = base
        self.token = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path, payload=None):
        require(path.startswith('/') and not path.startswith('//'), 'Invalid API path')
        headers = {'Accept':'application/json'}
        if self.token:
            headers['Authorization'] = 'Bearer '+self.token
        body = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(payload, allow_nan=False).encode()
        req = urllib.request.Request(self.base+path, data=body, headers=headers)
        try:
            with self.opener.open(req, timeout=45) as response:
                raw = response.read(8*1024*1024+1)
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code) from None
        except (OSError, TimeoutError):
            raise ApiError('transport') from None
        require(len(raw)<=8*1024*1024, 'API response too large')
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise ApiError('invalid JSON') from None


def valid_config(data):
    require(isinstance(data,dict) and set(data)==set(FIELDS), 'Unknown provider configuration shape')
    enabled, urls, keys, configs = (data[n] for n in FIELDS)
    require(type(enabled) is bool and isinstance(urls,list) and isinstance(keys,list)
            and len(urls)==len(keys) and all(isinstance(x,str) for x in urls+keys)
            and isinstance(configs,dict) and all(k in {str(i) for i in range(len(urls))}
                                               and isinstance(v,dict) for k,v in configs.items()),
            'Invalid provider configuration; no changes made')
    # Known redaction placeholders are not safe round-trip values. Other masking
    # schemes cannot be detected generically; require explicit operator approval.
    require(not any(k and (re.fullmatch(r'[*•]+',k) or re.search(r'\*{3,}|•{3,}|redacted|masked',k,re.I))
                    for k in keys), 'Possible masked provider key; refusing update')
    return data


def merge_provider(current, url, key, allow_existing=False):
    old = valid_config(current)
    require(re.fullmatch(r'[0-9a-f]{64}',key) is not None, 'Invalid Airony key format')
    urls, keys = old[FIELDS[1]], old[FIELDS[2]]
    matches = [i for i,v in enumerate(urls) if v.rstrip('/')==url]
    require(len(matches)<=1, 'Duplicate Airony provider URLs')
    new = copy.deepcopy(old)
    if matches:
        i = matches[0]
        require(urls[i]==url and keys[i]==key, 'Existing Airony provider differs; manual review required')
    else:
        i = len(urls)
        new[FIELDS[1]].append(url)
        new[FIELDS[2]].append(key)
        # No speculative provider-specific fields: use API defaults.
    new[FIELDS[0]]=True
    if new!=old and urls:
        require(allow_existing, 'Existing providers present; review and explicitly approve preserving them')
        require(old[FIELDS[0]] or not any(j!=i for j in range(len(urls))),
                'Enabling OpenAI would also enable existing providers; manual review required')
    return new,i


def profile(model_id, direct=False):
    require(isinstance(model_id,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}',model_id)
            and not model_id.startswith('agent:'), 'Invalid model ID')
    capabilities = CAPS.copy()
    params = {}
    if direct:
        require(model_id in DIRECT_REFERENCE, 'No complete direct reference profile for this model')
        capabilities.pop('file_context')
        capabilities['builtin_tools']=True
        params = DIRECT_QWEN.copy()
    return {'id':model_id,'base_model_id':None,'name':model_id,'is_active':True,
            'meta':{'capabilities':capabilities,'builtinTools':dict.fromkeys(TOOL_NAMES,False)},
            'params':params}


GAMMA_ID = 'airony-gamma-r10-r2'
GAMMA_BASE = 'Qwen4-35B-A3B-Q4-code-IQ4_XS:latest'
GAMMA_DIGEST = '176c03030f6e1901040f114de18083786cc9dc9060775a1209d40299d1e5573d'
GAMMA_R2 = """- Use Python for deterministic calculations and searches. Do not repeat them by hand before or after execution.
- Check inputs and definitions. Report conflicting inputs without guessing which is correct.
- Track what each quantity is measured per. Carry units through to the requested output and apply each conversion exactly once.
- For optimization, evaluate the stated objective over all required candidates using unrounded values.
- Keep full precision until final output.
- In the same Python run, independently verify the key final result whenever practical. Use a different formula or representation that could expose an error in the first method.
- If a check fails or you find a specific inconsistency, investigate it in Python. Once checks pass and no conflict remains, return the result directly.
- Follow the requested output format exactly."""


def gamma_profile():
    require(hashlib.sha256(GAMMA_R2.encode()).hexdigest() ==
            '83fc8ec72daf8fd917184bd690d9bb4823022d9d8bf5dd986b96af255d268855',
            'Gamma R2 prompt mismatch')
    return {
        'id': GAMMA_ID, 'base_model_id': GAMMA_BASE, 'name': 'Airony Gamma R1.0 (R2)',
        'is_active': True, 'access_grants': [],
        'params': {
            'temperature': 0.4, 'system': GAMMA_R2, 'seed': 42, 'num_ctx': 16384,
            'max_tokens': 12288, 'top_k': 20, 'top_p': 0.95, 'think': True,
            'presence_penalty': 0, 'repeat_penalty': 1, 'reasoning_tags': False,
            'custom_params': {'draft_num_predict': '4'}},
        'meta': {
            'description': 'Technical calculations with native Code Interpreter and R2.',
            'capabilities': dict(CAPS, builtin_tools=True, usage=True, citations=False),
            'builtinTools': dict.fromkeys(('automations','calendar','chats','knowledge',
                'memory','models','notes','skills','time','todos','tools','user_input','users'), False),
            'defaultFeatureIds': ['code_interpreter'],
            'knowledge': None, 'tags': []}}


def check_gamma_base(tags):
    require(isinstance(tags, dict) and isinstance(tags.get('models'), list), 'Invalid Ollama catalog')
    rows = [r for r in tags['models'] if isinstance(r,dict) and
            str(r.get('name')).casefold() == GAMMA_BASE.casefold()]
    require(len(rows) == 1 and rows[0]['name'] == GAMMA_BASE,
            'Gamma base missing or ambiguous. Import the exact Ollama tag first.')
    require(rows[0].get('digest') in (GAMMA_DIGEST, 'sha256:'+GAMMA_DIGEST),
            'Gamma manifest differs. Inspect the import before continuing.')


def gamma_preflight(api, tags):
    check_gamma_base(tags)
    catalog = api.request('/api/models')
    require(isinstance(catalog,dict) and isinstance(catalog.get('data'),list),
            'Invalid WebUI model list')
    rows = [r for r in catalog['data'] if isinstance(r,dict)]
    bases = [r for r in rows if str(r.get('id')).casefold() == GAMMA_BASE.casefold()]
    require(len(bases)==1 and bases[0]['id']==GAMMA_BASE and bases[0].get('owned_by')=='ollama',
            'Expected one exact Ollama base in WebUI. Check provider and refresh model list.')
    provider = bases[0].get('ollama')
    require(isinstance(provider,dict) and provider.get('digest') in (GAMMA_DIGEST,'sha256:'+GAMMA_DIGEST),
            'WebUI did not confirm the Gamma manifest. Check the provider and its cached list.')
    ids = [r['id'] for r in rows if str(r.get('id')).casefold()==GAMMA_ID.casefold()]
    current = get_profile(api, GAMMA_ID)
    if current is None:
        require(not ids, 'Gamma ID already visible. Review before creating a profile.')
    else:
        require(ids in ([],[GAMMA_ID]), 'Gamma ID collision')
        verify_gamma(current)
    return gamma_profile()


def verify_gamma(actual):
    desired = gamma_profile()
    require(isinstance(actual,dict) and isinstance(actual.get('meta'),dict),
            'Missing Gamma profile or metadata')
    def exact(value):
        return json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':'))
    for field in ('id','name','base_model_id','is_active','access_grants','params'):
        require(field in actual and exact(actual[field])==exact(desired[field]),
                'Gamma field differs: '+field+'. Review manually.')
    for field,value in desired['meta'].items():
        require(field in actual['meta'] and exact(actual['meta'][field])==exact(value),
                'Gamma metadata differs: '+field+'. Review manually.')
    for field in ('toolIds','skillIds','filterIds','actionIds','subagents','defaultFilterIds'):
        require(actual['meta'].get(field) in (None,[]), 'Extra Gamma integration. Review manually.')


def verify_profile(actual, desired):
    if desired.get('id')==GAMMA_ID:
        require(desired==gamma_profile(), 'Reserved Gamma profile ID')
        return verify_gamma(actual)
    require(isinstance(actual,dict) and actual.get('id')==desired['id'] and
            'base_model_id' in actual and actual['base_model_id'] is None and actual.get('is_active') is True,
            'Model record differs; refusing automatic replacement')
    meta, params = actual.get('meta'), actual.get('params')
    require(isinstance(meta,dict) and isinstance(params,dict), 'Invalid model metadata')
    for field in ('capabilities','builtinTools'):
        expected = desired['meta'][field]
        got = meta.get(field)
        require(isinstance(got,dict) and all(k in got and type(got[k]) is bool and got[k] is v for k,v in expected.items()),
                'Model tool settings differ; manual review required')
        if field=='builtinTools':
            require(all(v is False for v in got.values()), 'Unexpected enabled built-in tool')
    clean = {k:v for k,v in params.items() if not (k in ('custom_params','model_controls') and v=={})}
    require(clean==desired['params'], 'Model inference settings differ; manual review required')


def get_profile(api, model_id):
    try:
        return api.request('/api/v1/models/model?'+urllib.parse.urlencode({'id':model_id}))
    except ApiError as exc:
        if exc.status==404:
            return None
        raise


def model_ids(response):
    require(isinstance(response,dict) and isinstance(response.get('data'),list), 'Unexpected provider model catalog')
    ids = [v.get('id') for v in response['data'] if isinstance(v,dict)]
    require(len(ids)==len(response['data']) and all(isinstance(x,str) for x in ids)
            and len(ids)==len(set(ids)), 'Invalid provider model catalog')
    return set(ids)


def configure(api, url, key, models, desired, allow_existing=False):
    old = valid_config(api.request('/openai/config'))
    new,idx = merge_provider(old,url,key,allow_existing)
    # Check all selected records before any write; existing records are never overwritten.
    for item in desired:
        existing = get_profile(api,item['id'])
        if existing is not None:
            verify_profile(existing,item)
    if new!=old:
        require(api.request('/openai/config')==old, 'Provider configuration changed concurrently; abort')
        # Endpoint replaces entire provider state. Never print its response (contains keys).
        api.request('/openai/config/update',new)
    require(api.request('/openai/config')==new, 'Provider postflight mismatch; review configuration')
    require(model_ids(api.request('/openai/models/'+str(idx)))==set(models),
            'Airony provider catalog differs from installed aliases')
    created = 0
    for item in desired:
        existing = get_profile(api,item['id'])
        if existing is None:
            api.request('/api/v1/models/create',item)
            created += 1
        verify_profile(get_profile(api,item['id']),item)
    require(api.request('/openai/config')==new, 'Provider configuration changed during profile creation')
    return {'status':'PASS','provider_index':idx,'provider_changed':new!=old,
            'aliases':sorted(models),'profiles_verified':len(desired),'profiles_created':created}


def local_settings(repo):
    path = repo/'deploy/activate-runtime.py'
    raw = path.read_bytes()
    require(not path.is_symlink() and hashlib.sha256(raw).hexdigest()==ACTIVATOR_HASH, 'Activator integrity mismatch')
    mod = types.ModuleType('airony_activate_runtime')
    exec(compile(raw,str(path),'exec'),mod.__dict__)
    installer,modules = mod.load_installer(repo)
    settings,key,_,_ = mod.verify_install(repo,installer,modules)
    # Verify actual local container and exact image, not merely the planned endpoint.
    info = json.loads(mod.run(*mod.DOCKER,'inspect','airony-open-webui-1'))[0]
    mod.check_bindings(info,'open-webui',settings,
                       'sha256:701dac4f0be2877a5a5907d65f0a04b68e4b9ad2238ab088c295af626df65af5')
    return settings,key


def authenticate(api, session_token=False):
    require(sys.stdin.isatty(), 'Interactive terminal required for credentials')
    warnings.simplefilter('error', getpass.GetPassWarning)
    print('Use a single-administrator configuration window. Credentials are not logged.',flush=True)
    if session_token:
        api.token=getpass.getpass('WebUI administrator session token: ').strip()
    else:
        email=input('WebUI administrator email: ').strip()
        password=getpass.getpass('WebUI administrator password: ')
        response=api.request('/api/v1/auths/signin',{'email':email,'password':password})
        del password
        api.token=response.get('token') if isinstance(response,dict) else None
    require(isinstance(api.token,str) and re.fullmatch(r'[A-Za-z0-9_.~-]+',api.token),
            'No usable session token; MFA may require a separately obtained session')
    session=api.request('/api/v1/auths/')
    require(isinstance(session,dict) and session.get('role')=='admin','Administrator session required')


def apply(args):
    require(os.geteuid()==0 and args.apply, 'Root and explicit --apply required')
    require(sys.stdin.isatty(), 'Interactive terminal required for credentials')
    warnings.simplefilter('error', getpass.GetPassWarning)
    settings,key = local_settings(args.repo)
    api = Api('http://'+settings['webui_bind']+':'+str(settings['webui_port']))
    desired=[]
    if args.profiles:
        # Read only installed model identities, not model weights or inference.
        tags = Api('http://127.0.0.1:'+str(settings['ollama_port'])).request('/api/tags')
        require(isinstance(tags,dict) and isinstance(tags.get('models'),list), 'Invalid Ollama catalog')
        names = {x.get('name') for x in tags['models'] if isinstance(x,dict)}
        mapping = json.loads(Path('/opt/airony/backend/backend-config.json').read_text())['models']
        require(set(mapping)==set(settings['models']), 'Installed model alias mismatch')
        for alias,entry in sorted(mapping.items()):
            require(entry['model'] in names, 'Selected Ollama model not installed; acquire models first')
            desired.append(profile(alias))
        if args.reference_direct:
            for model in sorted({v['model'] for v in mapping.values()} & DIRECT_REFERENCE):
                desired.append(profile(model,True))
    require(not args.reference_direct or args.profiles, '--reference-direct requires --profiles')
    require(not args.gamma or args.profiles,'--gamma requires --profiles')
    authenticate(api,args.session_token)
    if args.gamma:
        require(GAMMA_ID not in settings['models'],'Gamma ID is a gateway alias')
        desired.append(gamma_preflight(api,tags))
    url='http://'+settings['gateway']+':'+str(settings['gateway_port'])+'/v1'
    result=configure(api,url,key,settings['models'],desired,args.preserve_existing_providers)
    print(json.dumps(result,indent=2))


class FakeApi:
    def __init__(self,config,aliases):
        self.config=copy.deepcopy(config);self.aliases=aliases;self.records={};self.writes=0
    def request(self,path,payload=None):
        if path=='/openai/config':return copy.deepcopy(self.config)
        if path=='/openai/config/update':
            self.config=copy.deepcopy(payload);self.writes+=1;return copy.deepcopy(payload)
        if path.startswith('/openai/models/'):
            return {'data':[{'id':i} for i in self.aliases]}
        if path.startswith('/api/v1/models/model?'):
            ident=urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)['id'][0]
            if ident not in self.records:raise ApiError(404)
            return copy.deepcopy(self.records[ident])
        if path=='/api/v1/models/create':
            assert payload['id'] not in self.records
            self.records[payload['id']]=copy.deepcopy(payload);self.writes+=1;return payload
        raise AssertionError('Unexpected mock request')


def reject(fn):
    try:fn()
    except (ValueError,ApiError):return
    raise AssertionError('Expected rejection')


def gamma_selftest():
    import copy
    empty = dict(zip(FIELDS,(True,[],[],{})))
    alias='qwen4-best-effort-pytools'
    remote={'id':GAMMA_BASE,'owned_by':'ollama','ollama':{'digest':GAMMA_DIGEST}}
    tags={'models':[{'name':GAMMA_BASE,'digest':GAMMA_DIGEST}]}
    class FakeGamma(FakeApi):
        def __init__(self):
            super().__init__(empty,[alias])
            self.rows=[copy.deepcopy(remote)]
            self.records['airony-gamma-r10']={'preserve':True}
            self.records['airony-gamma-lab']={'preserve':True}
        def request(self,path,payload=None):
            if path=='/api/models':return {'data':copy.deepcopy(self.rows)}
            return super().request(path,payload)
    def attempt(fake,models=tags):
        desired=[profile(alias),gamma_preflight(fake,models)]
        return configure(fake,'http://172.30.42.1:8090/v1','a'*64,[alias],desired)
    fake=FakeGamma()
    prior=copy.deepcopy(fake.records)
    assert attempt(fake)['profiles_created']==2
    fake.rows.append({'id':GAMMA_ID})
    assert attempt(fake)['profiles_created']==0 and fake.writes==3
    assert all(fake.records[k]==v for k,v in prior.items())
    assert fake.records[alias]==profile(alias)
    for info in ([],tags['models']*2,[{'name':GAMMA_BASE,'digest':'0'*64}]):
        f=FakeGamma()
        reject(lambda:attempt(f,{'models':info}))
        assert f.writes==0
    for rows in ([],[remote]*2,[dict(remote,owned_by='openai')],[dict(remote,ollama={})],
                 [dict(remote,ollama={'digest':'0'*64})],[remote,{'id':GAMMA_ID}]):
        f=FakeGamma()
        f.rows=rows
        reject(lambda:attempt(f))
        assert f.writes==0
    for path,value in [('base_model_id',None),('access_grants',[{'test':True}]),
            ('params.temperature',0.27),('params.think',1),('params.system','alternate'),
            ('params.custom_params.draft_num_predict',4),('meta.defaultFeatureIds',[]),
            ('meta.capabilities.builtin_tools',False),('meta.toolIds',['extra'])]:
        f=FakeGamma()
        row=gamma_profile()
        f.records[GAMMA_ID]=row
        parts=path.split('.')
        for field in parts[:-1]:row=row[field]
        row[parts[-1]]=value
        reject(lambda:attempt(f))
        assert f.writes==0
    print('Gamma R2 mock creation, reuse and 18 preflight rejections: PASS')


def selftest():
    url='http://172.30.42.1:8090/v1';key='a'*64;alias='qwen3.8-q4-pytools'
    empty=dict(zip(FIELDS,(True,[],[],{})))
    old=dict(zip(FIELDS,(True,['https://example.invalid/v1'],['synthetic-other-key'],{'0':{'enable':True,'prefix_id':'other'}})))
    new,i=merge_provider(old,url,key,True)
    assert i==1 and new[FIELDS[1]][:1]==old[FIELDS[1]] and new[FIELDS[2]][:1]==old[FIELDS[2]] and new[FIELDS[3]]==old[FIELDS[3]]
    assert len(old[FIELDS[1]])==1
    reject(lambda:merge_provider(old,url,key))
    masked=copy.deepcopy(old);masked[FIELDS[2]][0]='********'
    reject(lambda:merge_provider(masked,url,key,True))
    disabled=copy.deepcopy(old);disabled[FIELDS[0]]=False
    reject(lambda:merge_provider(disabled,url,key,True))
    reject(lambda:merge_provider(new,url,'b'*64,True))
    print('Provider preservation, explicit approval, masked-key and conflict rejection: PASS')
    wanted=[profile(alias),profile('qwen3.8:27b',True)]
    assert len(wanted[0]['meta']['builtinTools'])==13 and not any(wanted[0]['meta']['builtinTools'].values())
    assert not wanted[0]['meta']['capabilities']['builtin_tools'] and wanted[0]['params']=={}
    assert wanted[1]['params']==DIRECT_QWEN and 'file_context' not in wanted[1]['meta']['capabilities']
    reject(lambda:profile('qwen4:35b-a3b-best-effort',True))
    print('Reference PyTools and direct Q4/Q8 profile generation: PASS')
    fake=FakeApi(empty,[alias]);res=configure(fake,url,key,[alias],wanted)
    assert res['profiles_created']==2 and fake.writes==3
    res=configure(fake,url,key,[alias],wanted)
    assert res['profiles_created']==0 and fake.writes==3
    bad=copy.deepcopy(wanted[0]);bad['meta']['builtinTools']['code_interpreter']=True
    fake.records[alias]=bad
    reject(lambda:configure(fake,url,key,[alias],wanted));assert fake.writes==3
    other=FakeApi(old,[alias]);configure(other,url,key,[alias],[],True)
    assert other.config==new and other.writes==1
    missing=FakeApi(empty,[]);reject(lambda:configure(missing,url,key,[alias],[]))
    print('Mocked provider update, catalog verification, profile creation, idempotency and conflict refusal: PASS')
    assert NoRedirect().redirect_request(None,None,302,None,None,'http://example.invalid') is None
    reject(lambda:Api('http://example.invalid:3000'))
    print('Local literal endpoint and redirect refusal: PASS')
    gamma_selftest()
    print('WEBUI CONFIGURATION SELFTEST: PASS (mocked API; no live requests)')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('selftest')
    sub.add_parser('gamma-preview')
    a=sub.add_parser('apply');a.add_argument('--repo',type=Path,required=True)
    a.add_argument('--apply',action='store_true',required=True)
    a.add_argument('--profiles',action='store_true');a.add_argument('--reference-direct',action='store_true')
    a.add_argument('--session-token',action='store_true');a.add_argument('--preserve-existing-providers',action='store_true')
    a.add_argument('--gamma',action='store_true',help='Include separate Gamma R2 with an installed base')
    args=parser.parse_args()
    try:
        if args.command=='selftest':selftest()
        elif args.command=='gamma-preview':print(json.dumps([gamma_profile()],indent=2))
        else:apply(args)
    except (ValueError,ApiError) as exc:
        # All own messages are fixed; never dump HTTP bodies, config or credentials.
        if isinstance(exc,ApiError):print(str(exc),file=sys.stderr)
        else:print('FAIL: '+str(exc) if isinstance(exc,ValidationError) else 'FAIL: local validation error; inspect local state',file=sys.stderr)
        return 1
    except (Exception,KeyboardInterrupt):
        print('FAIL: unexpected error; inspect local state before retrying (no automatic rollback)',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
