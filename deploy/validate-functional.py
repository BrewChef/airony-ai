#!/usr/bin/env python3
"""AIT-11: single-model functional acceptance through local Open WebUI.
Use an exclusive test window. Journal correlation is not a request-ID trace.
No downloads, tuning, restarts, database edits or automatic retries.
"""
import argparse
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import types
import urllib.error
import urllib.request

VERSION = '0.1'
HASHES = {
    'activate-runtime.py': 'a130af2058104800a04c7f90f3bcecc22637609381722f18327eb5bcd32f0af7',
    'configure-webui.py': 'a655ee5290966ab1a85469fbd7cfb49d2a885ff709f568f0fff5b3329c3f801a',
    'model-integration.py': '6cc4e8b9990951a0d11797bcec576e89842d3ebde8ef8d125fe110cf7b86de9c',
}
UNIT = 'airony-backend.service'
UNITS = (UNIT, 'airony-gateway.service')
REGISTRY = Path('/opt/airony/deployment/model-registrations.json')
CONFIG = Path('/opt/airony/backend/backend-config.json')
PLAN = Path('/opt/airony/deployment/plan.json')
PROMPT = ('Use execute_python to calculate math.sqrt(4234). '
          'Return the numerical result with at least 9 decimal places.')
ENV = {'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','HOME':'/root','LANG':'C','LC_ALL':'C'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(repo, name):
    path = repo / 'deploy' / name
    require(path.is_file() and not path.is_symlink(), 'Missing or unsafe module: '+name)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == HASHES[name], 'Module integrity mismatch: '+name)
    mod = types.ModuleType('airony_'+name.replace('-','_').replace('.py',''))
    mod.__file__ = str(path)
    exec(compile(raw, str(path), 'exec'), mod.__dict__)
    return mod


def cmd(*args, timeout=30):
    r = subprocess.run(args, env=ENV, cwd='/', capture_output=True, text=True, timeout=timeout)
    require(r.returncode == 0, 'Command failed: '+Path(args[0]).name)
    return r.stdout.strip()


def invocation(unit):
    require(cmd('/usr/bin/systemctl','is-active',unit)=='active', 'Inactive service: '+unit)
    value = cmd('/usr/bin/systemctl','show','--property=InvocationID','--value',unit)
    require(re.fullmatch(r'[0-9a-f]{32}',value) is not None and value != '0'*32,
            'Missing service invocation identity')
    return value


def journal(inv, *, cursor=None, latest=False):
    args = ['/usr/bin/journalctl','--boot=0','--unit='+UNIT,'--no-pager',
            '--quiet','--output=json','--all','_SYSTEMD_INVOCATION_ID='+inv]
    if latest:
        args += ['--lines=100']
    elif cursor is not None:
        args += ['--after-cursor='+cursor]
    else:
        raise ValueError('Journal cursor required')
    raw = cmd(*args)
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    for r in records:
        require(isinstance(r,dict) and r.get('_SYSTEMD_INVOCATION_ID')==inv
                and isinstance(r.get('__CURSOR'),str), 'Journal identity mismatch')
    return records


def event(record):
    msg = record.get('MESSAGE')
    if not isinstance(msg,str):
        return None
    for prefix, kind in (('INFO Starting model: ','start'),
                         ('INFO Completed model: ','complete'),
                         ('INFO TELEMETRY ','telemetry')):
        if msg.startswith(prefix):
            return kind, msg[len(prefix):]
    if 'Telemetry failed:' in msg or 'Request failed:' in msg:
        return 'failure', None
    return None


def baseline(records):
    require(bool(records), 'No journal baseline; cannot establish test window')
    events = [e for r in records if (e:=event(r)) is not None]
    require(not events or events[-1][0]=='telemetry',
            'Previous model request not conclusively finished in current journal; review before testing')
    return records[-1]['__CURSOR']


def verify_telemetry(records, alias):
    events = [e for r in records if (e:=event(r)) is not None]
    require([k for k,_ in events]==['start','complete','telemetry'],
            'Expected exactly one complete model request in journal window')
    require(events[0][1]==alias and events[1][1]==alias+', status: ok',
            'Journal model or completion status mismatch')
    data = json.loads(events[2][1])
    require(isinstance(data,dict) and data.get('model')==alias and data.get('status')=='ok',
            'Telemetry model or status mismatch')
    calls, attempted, successful = (data.get(k) for k in
        ('python_calls','python_calls_attempted','python_calls_ok'))
    require(all(type(x) is int for x in (calls,attempted,successful)) and calls>0
            and calls==attempted==successful, 'Python calls missing, failed or inconsistent')
    tools = data.get('tools')
    require(isinstance(tools,list) and len(tools)==calls, 'Tool records missing or inconsistent')
    for i, tool in enumerate(tools,1):
        require(isinstance(tool,dict) and type(tool.get('number')) is int and tool['number']==i
                and tool.get('status')=='ok' and type(tool.get('exit_code')) is int
                and tool['exit_code']==0 and tool.get('cleanup_ok') is True,
                'Python execution or cleanup failed')
    require(type(data.get('ollama_calls')) is int and data['ollama_calls']>=2,
            'Incomplete inference sequence')
    return {k:data.get(k) for k in ('model','status','ollama_calls','python_calls',
            'python_calls_attempted','python_calls_ok','python_total_seconds','elapsed_seconds',
            'tools')}


def verify_answer(response, alias):
    require(isinstance(response,dict) and response.get('model')==alias,
            'Completion model identity mismatch')
    choices = response.get('choices')
    require(isinstance(choices,list) and len(choices)==1 and isinstance(choices[0],dict),
            'Unexpected completion shape')
    choice = choices[0]
    require(choice.get('finish_reason')=='stop', 'Completion did not finish normally')
    message = choice.get('message')
    require(isinstance(message,dict) and message.get('role')=='assistant' and
            not message.get('tool_calls') and isinstance(message.get('content'),str),
            'Expected a final assistant answer')
    answer = re.sub(r'<think>.*?</think>', '', message['content'], flags=re.S|re.I).strip()
    require(not re.search(r'</?think>',answer,re.I), 'Unclosed reasoning block')
    # Corrected PY234 regex: one backslash in the raw string. Reject partial
    # matches inside signed numbers, exponent notation or longer tokens.
    numbers = re.findall(r'(?<![\w.])[-+]?\d+\.\d{9,}(?:[eE][-+]?\d+)?(?![\w]|\.\d)',
                         answer.replace('\u2212','-'))
    with localcontext() as ctx:
        ctx.prec=40
        expected = Decimal(4234).sqrt()
        try:
            ok = bool(numbers) and all(abs(Decimal(n)-expected)<=Decimal('0.0000000005') for n in numbers)
        except (InvalidOperation, ArithmeticError):
            ok = False
    require(ok, 'Final numerical result absent, ambiguous or incorrect')
    return {'expected':str(expected),'matched_numbers':numbers,'answer':answer[:2000]}


def route(api,w,settings,key,alias):
    cfg = w.valid_config(api.request('/openai/config'))
    url = 'http://'+settings['gateway']+':'+str(settings['gateway_port'])+'/v1'
    matches = [i for i,u in enumerate(cfg['OPENAI_API_BASE_URLS']) if u.rstrip('/')==url]
    require(cfg['ENABLE_OPENAI_API'] and len(matches)==1, 'Airony provider missing or ambiguous')
    i = matches[0]
    require(cfg['OPENAI_API_KEYS'][i]==key, 'Airony provider key differs from local installation')
    require(w.model_ids(api.request('/openai/models/'+str(i)))==set(settings['models']),
            'Airony provider catalog differs from runtime registry')
    w.verify_profile(w.get_profile(api,alias),w.profile(alias))
    data = api.request('/api/models')
    require(isinstance(data,dict) and isinstance(data.get('data'),list), 'Invalid WebUI runtime catalog')
    matches = [m for m in data['data'] if isinstance(m,dict) and m.get('id')==alias]
    require(len(matches)==1 and matches[0].get('owned_by')=='openai'
            and type(matches[0].get('urlIdx')) is int and matches[0]['urlIdx']==i,
            'WebUI does not identify the selected alias as the local Airony provider')
    return i


def web_api(w, base, timeout):
    # Reuse local endpoint, no-proxy and no-redirect checks from AIT-09.
    # Extend request timeout only for the potentially long inference.
    class API(w.Api):
        def request(self,path,payload=None):
            require(path.startswith('/') and not path.startswith('//'), 'Invalid API path')
            headers={'Accept':'application/json'}
            if self.token:
                headers['Authorization']='Bearer '+self.token
            body=None
            if payload is not None:
                headers['Content-Type']='application/json'
                body=json.dumps(payload,allow_nan=False).encode()
            req=urllib.request.Request(self.base+path,data=body,headers=headers)
            try:
                with self.opener.open(req,timeout=timeout if path=='/api/chat/completions' else 120) as r:
                    require(r.status==200, 'Unexpected HTTP status')
                    raw=r.read(8*1024*1024+1)
            except urllib.error.HTTPError as e:
                raise w.ApiError(e.code) from None
            except (OSError,TimeoutError):
                raise w.ApiError('transport') from None
            require(len(raw)<=8*1024*1024, 'Response exceeds limit')
            return json.loads(raw)
    return API(base)


def snapshot():
    paths=(CONFIG,Path('/etc/airony/gateway-config.json'),PLAN,REGISTRY)
    return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths}


def validate(args, report):
    require(os.geteuid()==0 and args.run and args.exclusive,
            'Root, --run and --exclusive required; no other requests or model changes during test')
    require(sys.stdin.isatty(), 'Interactive terminal required')
    repo=args.repo
    require(repo.is_absolute() and repo.is_dir(), 'Use absolute repository path')
    a,w,m=(load(repo,name) for name in HASHES)
    report['stage']='runtime_integrity'
    settings,key=w.local_settings(repo)
    info=json.loads(a.run(*a.DOCKER,'inspect','airony-ollama-1'))[0]
    a.check_bindings(info,'ollama',settings,'sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd')
    require(args.alias in settings['models'], 'Alias not registered')
    states={u:invocation(u) for u in UNITS}
    report['services']='PASS'
    before=snapshot()
    mapping=json.loads(CONFIG.read_bytes())['models']
    baseline_models=json.loads(PLAN.read_bytes())['models']
    oll=m.API('http://127.0.0.1:'+str(settings['ollama_port']))
    report['stage']='model_identity'
    version=oll.request('/api/version').get('version')
    require(version=='0.40.21', 'Unexpected Ollama version')
    row=m.inspect(oll,mapping[args.alias]['model'])
    require(row['alias']==args.alias and row['entry']==mapping[args.alias], 'Model registration mismatch')
    if args.alias not in baseline_models:
        require(json.loads(REGISTRY.read_bytes())['registrations'][args.alias]==row, 'Registered model identity changed')
    else:
        require(row['classification']=='REFERENCE_IDENTITY', 'Unknown baseline model identity')
    report['model']={k:row[k] for k in ('model','digest','alias','capabilities')}
    report['ollama_version']=version
    report['model_identity']='PASS'
    report['stage']='webui_authentication'
    api=web_api(w,'http://'+settings['webui_bind']+':'+str(settings['webui_port']),args.timeout)
    w.authenticate(api,args.session_token)
    report['stage']='webui_routing'
    report['provider_index']=route(api,w,settings,key,args.alias)
    report['routing']='PASS'
    require(snapshot()==before and all(invocation(u)==v for u,v in states.items()), 'Runtime changed before inference')
    report['stage']='journal_baseline'
    inv=states[UNIT]
    cursor=baseline(journal(inv,latest=True))
    report['backend_invocation']=inv
    report['journal_start_cursor']=cursor
    report['stage']='inference'
    print('Running one functional request; no automatic retries.',file=sys.stderr,flush=True)
    start=time.monotonic()
    try:
        response=api.request('/api/chat/completions',{'model':args.alias,
            'messages':[{'role':'user','content':PROMPT}],'stream':False})
    finally:
        report['request_elapsed_seconds']=round(time.monotonic()-start,3)
    report['stage']='answer'
    # Collect independently: if answer fails, still retain the telemetry outcome.
    answer_ok=False
    try:
        report['answer']=verify_answer(response,args.alias)
        answer_ok=True
    except (ValueError,TypeError) as exc:
        report['answer_error']=str(exc)
    report['numeric_result']='PASS' if answer_ok else 'FAIL'
    report['stage']='telemetry'
    # Flush already-written records before collecting; does not restart services.
    cmd('/usr/bin/journalctl','--sync',timeout=30)
    records=journal(inv,cursor=cursor)
    if records:
        report['journal_end_cursor']=records[-1]['__CURSOR']
    report['telemetry']=verify_telemetry(records,args.alias)
    report['python_execution']='PASS'
    report['stage']='postflight'
    require(snapshot()==before and all(invocation(u)==v for u,v in states.items()), 'Runtime changed during inference')
    require(m.inspect(oll,row['model'])==row, 'Model identity or capability changed during inference')
    require(route(api,w,settings,key,args.alias)==report['provider_index'], 'WebUI route changed during inference')
    report['postflight']='PASS'
    require(answer_ok,'Numerical acceptance failed despite successful Python telemetry')
    report['status']='PASS'
    report['stage']='complete'


def reject(fn):
    try: fn()
    except (ValueError,TypeError): return
    raise AssertionError('Expected rejection')


def selftest(repo=None):
    alias='qwen3.8-q4-pytools'
    def answer(value,model=alias,finish='stop'):
        return {'model':model,'choices':[{'finish_reason':finish,'message':{'role':'assistant','content':value}}]}
    for value in ('65.069193940','The answer is **65.069193939989759**.',
                  '<think>Incorrect 99.999999999</think>65.069193939989759',
                  '65.069193939989759.'):
        verify_answer(answer(value),alias)
    for value in ('65.06919394','-65.069193939989759','−65.069193939989759',
                  '65.069193939989759e2','65.069193939989759 and 66.000000000',
                  '<think>65.069193939989759</think>wrong','<think>65.069193939989759'):
        reject(lambda:verify_answer(answer(value),alias))
    reject(lambda:verify_answer(answer('65.069193940','other'),alias))
    reject(lambda:verify_answer(answer('65.069193940',finish='length'),alias))
    print('Numeric precision, corrected regex, reasoning exclusion and model/finish checks: PASS')
    def records(data):
        return [{'MESSAGE':'INFO Starting model: '+alias},
                {'MESSAGE':'INFO Completed model: '+alias+', status: ok'},
                {'MESSAGE':'INFO TELEMETRY '+json.dumps(data)}]
    good={'model':alias,'status':'ok','ollama_calls':2,'python_calls':1,
          'python_calls_attempted':1,'python_calls_ok':1,'tools':[{'number':1,'status':'ok','exit_code':0,'cleanup_ok':True}]}
    verify_telemetry(records(good),alias)
    for delta in ({'python_calls':0},{'python_calls_attempted':2},{'python_calls_ok':0},
                  {'model':'other'},{'status':'incomplete'},{'tools':[]},
                  {'tools':[{'number':1,'status':'ok','exit_code':0,'cleanup_ok':False}]},
                  {'tools':[{'number':1,'status':'ok','exit_code':1,'cleanup_ok':True}]}):
        reject(lambda:verify_telemetry(records(good|delta),alias))
    reject(lambda:verify_telemetry(records(good)*2,alias))
    reject(lambda:verify_telemetry(records(good)[1:],alias))
    reject(lambda:baseline([{'MESSAGE':'INFO Starting model: '+alias,'__CURSOR':'c'}]))
    assert baseline([{'MESSAGE':'INFO Listening on /run/airony/backend.sock','__CURSOR':'c'}])=='c'
    print('Journal window, exact single-request sequence, Python execution and cleanup rejection: PASS')
    if repo is not None:
        require(repo.is_absolute(),'Use absolute repository path')
        _,w,_=(load(repo,name) for name in HASHES)
        settings={'gateway':'172.30.42.1','gateway_port':8090,'models':[alias]}
        key='a'*64
        cfg={'ENABLE_OPENAI_API':True,'OPENAI_API_BASE_URLS':['http://172.30.42.1:8090/v1'],
             'OPENAI_API_KEYS':[key],'OPENAI_API_CONFIGS':{}}
        class Fake(w.FakeApi):
            def request(self,path,payload=None):
                if path=='/api/models': return {'data':self.runtime}
                return super().request(path,payload)
        api=Fake(cfg,[alias]);api.records[alias]=w.profile(alias)
        api.runtime=[{'id':alias,'owned_by':'openai','urlIdx':0}]
        assert route(api,w,settings,key,alias)==0 and api.writes==0
        reject(lambda:route(api,w,settings,'b'*64,alias))
        api.runtime[0]['urlIdx']=1
        reject(lambda:route(api,w,settings,key,alias))
        api.runtime[0]['urlIdx']=0;api.runtime*=2
        reject(lambda:route(api,w,settings,key,alias))
        print('Pinned module integrity, mocked local route and wrong-key/index/duplicate rejection: PASS')
    print('FUNCTIONAL VALIDATION SELFTEST: PASS (no live requests or system changes)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path)
    sub=p.add_subparsers(dest='operation',required=True)
    sub.add_parser('selftest')
    r=sub.add_parser('validate')
    r.add_argument('alias')
    r.add_argument('--run',action='store_true')
    r.add_argument('--exclusive',action='store_true')
    r.add_argument('--session-token',action='store_true')
    r.add_argument('--timeout',type=int,default=1800)
    args=p.parse_args()
    if args.operation=='selftest':
        selftest(args.repo)
        return 0
    if args.repo is None or not 1<=args.timeout<=7200:
        p.error('validate requires --repo and a timeout in 1..7200 seconds')
    report={'version':VERSION,'status':'REVIEW REQUIRED','stage':'preflight',
            'scope':'single selected model; exclusive-window correlation, not a request-ID trace',
            'numeric_result':'NOT PERFORMED','python_execution':'NOT PERFORMED'}
    try:
        validate(args,report)
    except (Exception,KeyboardInterrupt) as exc:
        # No exception bodies from HTTP, subprocesses or third-party modules.
        # They may contain sensitive data. Stage and error type are retained.
        report['error_type']=type(exc).__name__
        if type(exc) is ValueError and report['stage'] in ('answer','telemetry','postflight'):
            # Our telemetry/answer errors are static; postflight may be external.
            if report['stage']!='postflight' and not isinstance(exc,json.JSONDecodeError):
                report['validation_error']=str(exc)
        report['retry']='Check current runtime activity and journal before retrying; no automatic retry or cancellation.'
    print(json.dumps(report,indent=2,allow_nan=False))
    return 0 if report['status']=='PASS' else 1


if __name__=='__main__':
    sys.exit(main())
