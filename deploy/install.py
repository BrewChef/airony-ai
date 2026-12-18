#!/usr/bin/env python3
"""Airony AIT: orchestrate existing modules on a prepared, clean Docker host.
Run runtime once, create your own WebUI administrator, then run finish.
No automatic host package changes, firewall activation, inference or model tuning.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types

VERSION = '0.1'
PYTHON = '/usr/bin/python3'
HASHES = {
    'ollama-lan.py': '01ee801d3afff397795cc46f110ddfbcbab6e943cd0aeaa32210b6447a54c7f5',
    'preflight.py': '40f7d8d02649e64ae29217d535b30f644b5ee58a25b4330253ed84b7ea5be920',
    'prepare-images.py': 'b471db879638f75a7e253d1e2e2d51b07092d8519f112a15594177d10cbf17f1',
    'plan-deployment.py': '0a8cbc5dbe6e53ce2b79df2db76096f20a594648f8389b3a4692927e76a6f8e5',
    'assemble-runtime.py': '8cfc3844708e1437443a3d40bb2b6979b00d61efff489b60261f3db22718e23d',
    'install-runtime.py': '7b473fb4400e0377226e2325fbbf3a931912a6d0f2defc8175b484e47103f0d0',
    'activate-runtime.py': 'a130af2058104800a04c7f90f3bcecc22637609381722f18327eb5bcd32f0af7',
    'configure-webui.py': 'a655ee5290966ab1a85469fbd7cfb49d2a885ff709f568f0fff5b3329c3f801a',
    'model-acquisition.py': '8d6c97b28a6d42dcb15d8a405e8c321f1320fbf3b1c2521e9dc16e36de72fc9b',
    'model-integration.py': '6cc4e8b9990951a0d11797bcec576e89842d3ebde8ef8d125fe110cf7b86de9c',
    'register-model.py': '01947765c317f0026bf20fdc37f9678c187f0da222e2b8bb5e182fc01ad9e484',
    'prepare-host.sh': '4bcd72a6789b61a740e8a16845bef7bc6342b983771db78eb10aaaf991e9220f',
}
SELECTION = {'q4':'qwen3.8:27b','q8':'qwen3.8:27b-q8_0','best-effort':'qwen4:35b-a3b-best-effort',
    'q4-best-effort': 'qwen3.8:27b-best-effort',
    'q8-best-effort': 'qwen3.8:27b-q8_0-best-effort',
}
ALIAS = {'q4':'qwen3.8-q4-pytools','q8':'qwen3.8-q8-pytools','best-effort':'qwen4-best-effort-pytools',
    'q4-best-effort': 'qwen3.8-q4-best-effort-pytools',
    'q8-best-effort': 'qwen3.8-q8-best-effort-pytools',
}
ENV = {'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','HOME':'/root','LANG':'C','LC_ALL':'C'}


def require(ok, msg):
    if not ok: raise ValueError(msg)


def verify_modules(repo):
    require(repo.is_absolute() and repo.is_dir(), 'Use absolute repository path')
    for name, expected in HASHES.items():
        path=repo/'deploy'/name
        require(path.is_file() and not path.is_symlink(), 'Missing or unsafe module: '+name)
        require(hashlib.sha256(path.read_bytes()).hexdigest()==expected, 'Module integrity failure: '+name)
    print('Orchestration module dependencies: PASS',flush=True)


def load(repo,name):
    path=repo/'deploy'/name
    raw=path.read_bytes()
    require(not path.is_symlink() and hashlib.sha256(raw).hexdigest()==HASHES[name], 'Module changed: '+name)
    m=types.ModuleType('airony_'+name.replace('-','_').replace('.py',''))
    m.__file__=str(path)
    exec(compile(raw,str(path),'exec'),m.__dict__)
    return m


def module_command(repo,name,*args):
    return [PYTHON,'-I','-B','-u',str(repo/'deploy'/name),*args]


def selected(args):
    models=args.models or ['q4']
    require(len(models)==len(set(models)) and set(models)<=SELECTION.keys(),'Select distinct reference models')
    return models


def runtime_steps(args):
    repo=args.repo
    models=selected(args)
    require(args.webui_bind=='127.0.0.1' or args.allow_nonloopback_webui,
            'Explicit --allow-nonloopback-webui required for external binding')
    common=['--subnet',args.subnet,'--gpu',args.gpu,'--webui-bind',args.webui_bind,
            '--webui-port',str(args.webui_port),'--ollama-port',str(args.ollama_port),'--gateway-port',str(args.gateway_port)]
    install=module_command(repo,'install-runtime.py','apply','--repo',str(repo),'--install',*common)
    for model in models: install+=['--model','qwen4' if model=='best-effort' else model]
    activate=module_command(repo,'activate-runtime.py','apply','--repo',str(repo),'--activate')
    if args.allow_nonloopback_webui: activate+=['--allow-nonloopback-webui']
    return [('Target preflight',module_command(repo,'preflight.py','check',*common)),
            ('Runtime installation',install),('Runtime activation',activate)]


def baseline_selection(mapping):
    require(isinstance(mapping,dict) and bool(mapping),'No reference model selection')
    result=[]
    for alias,entry in mapping.items():
        key=next((k for k in ALIAS if ALIAS[k]==alias),None)
        require(key is not None and entry['model']==SELECTION[key],'Unexpected initial model mapping; use model registration separately')
        if key in ('q4-best-effort', 'q8-best-effort'):
            require(entry == {'model': SELECTION[key], 'think': 'medium', 'options': {}},
                    'Unexpected Qwen3.8 Best Effort route settings')
        result.append(key)
    return result


def finish_steps(args,settings,mapping):
    repo=args.repo
    models=baseline_selection(mapping)
    require(sorted(mapping)==sorted(settings['models']),'Initial registry changed; use standalone model tools')
    endpoint='http://127.0.0.1:'+str(settings['ollama_port'])
    steps=[]
    if args.download:
        steps.append(('Acquire selected reference models',module_command(repo,'model-acquisition.py','acquire','--endpoint',endpoint,'--models',*models,'--apply')))
    steps.append(('Verify selected model identities',module_command(repo,'model-acquisition.py','check-local','--endpoint',endpoint,'--models',*models)))
    web=module_command(repo,'configure-webui.py','apply','--repo',str(repo),'--apply','--profiles','--reference-direct')
    if args.gamma: web+=['--gamma']
    if args.session_token: web+=['--session-token']
    if args.preserve_existing_providers: web+=['--preserve-existing-providers']
    steps.append(('Configure WebUI provider and profiles',web))
    return steps


def execute(steps,run):
    for title,command in steps:
        print('\n=== '+title+' ===',flush=True)
        try: run(command)
        except (subprocess.CalledProcessError, OSError, KeyboardInterrupt):
            raise RuntimeError('Stopped at '+title+'; inspect target before retrying. No global rollback.') from None
        print(title+': PASS',flush=True)


def run_command(command):
    subprocess.run(command,check=True,env=ENV,cwd='/',stdin=None)


def runtime(args):
    steps=runtime_steps(args)
    # Verify all inputs and firewall policy before creating accounts or pulling images.
    a=load(args.repo,'activate-runtime.py')
    installer,modules=a.load_installer(args.repo)
    installer.verify_reference(args.repo,modules)
    a.firewall_ready(a.run(a.UFW,'status','verbose'))
    modules['planner'].generate(args.repo,subnet=args.subnet,gateway_uid=1234,
        executor_image_id='sha256:'+'a'*64,gpu=args.gpu,webui_bind=args.webui_bind,
        webui_port=args.webui_port,ollama_port=args.ollama_port,gateway_port=args.gateway_port,
        models=tuple('qwen4' if k=='best-effort' else k for k in selected(args)))
    execute(steps,run_command)
    print(json.dumps({'status':'RUNTIME_ACTIVATED','webui_url':f'http://{args.webui_bind}:{args.webui_port}',
        'next':'Create a local WebUI administrator; run finish interactively',
        'models_downloaded':'NO','functional_validation':'PENDING'},indent=2))


def prepare_gamma(args,settings,mapping,a,w,info):
    require(args.apply and args.gamma,'--gamma-gguf requires --gamma and --apply')
    selected = baseline_selection(mapping)
    require(sorted(mapping)==sorted(settings['models']),'Initial registry changed')
    port = settings['ollama_port']
    cid = info.get('Id','')
    require(isinstance(cid,str) and len(cid)==64 and all(c in '0123456789abcdef' for c in cid),
            'Invalid Ollama container ID')
    require(any(m.get('Destination')=='/root/.ollama' and m.get('Name')=='airony_ollama_data'
                and m.get('RW') is True for m in info['Mounts']),'Unexpected Ollama volume')
    def inside(*command):
        return a.run(*a.DOCKER,'exec',cid,*command,timeout=7200)
    module = load(args.repo,'model-acquisition.py')
    try:
        api = module.API('http://127.0.0.1:'+str(port))
        module.gamma_import(api,port,args.gamma_gguf,w.GAMMA_BASE,w.GAMMA_DIGEST,
                            inside,selected,args.download,apply=args.apply)
    except module.Failure as exc:
        raise ValueError(str(exc)) from None


def finish(args):
    require(sys.stdin.isatty() and sys.stdout.isatty(),'Interactive terminal required for WebUI administration')
    a=load(args.repo,'activate-runtime.py')
    w=load(args.repo,'configure-webui.py')
    settings,key=w.local_settings(args.repo)
    require(not os.path.lexists('/opt/airony/deployment/model-registrations.json'),
            'Initial finish is not a model registration operation')
    for unit in a.UNITS:
        require(a.run(a.SYSTEMCTL,'is-active',unit)=='active','Inactive runtime service: '+unit)
    info=json.loads(a.run(*a.DOCKER,'inspect','airony-ollama-1'))[0]
    a.check_bindings(info,'ollama',settings,'sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd')
    require(a.http_json(f"http://127.0.0.1:{settings['ollama_port']}/api/version")['version']=='0.40.21','Unexpected Ollama version')
    mapping=json.loads(Path('/opt/airony/deployment/plan.json').read_bytes())['models']
    if args.gamma_gguf is not None:
        prepare_gamma(args,settings,mapping,a,w,info)
    if args.gamma:
        local=w.Api('http://127.0.0.1:'+str(settings['ollama_port']))
        w.check_gamma_base(local.request('/api/tags'))
    execute(finish_steps(args,settings,mapping),run_command)
    print(json.dumps({'status':'CONFIGURED','functional_validation':'PENDING','release_acceptance':'NOT PERFORMED'},indent=2))


def selftest(repo=None):
    p=parser()
    base=['--repo','/example/airony']
    args=p.parse_args(base+['runtime','--subnet','172.30.42.0/24','--apply'])
    steps=runtime_steps(args)
    assert [Path(c[4]).name for _,c in steps]==['preflight.py','install-runtime.py','activate-runtime.py']
    assert steps[1][1][-2:]==['--model','q4']
    assert '--allow-nonloopback-webui' not in steps[2][1]
    args=p.parse_args(base+['runtime','--subnet','172.30.42.0/24','--gpu','nvidia','--models','q8','best-effort','--webui-bind','192.168.1.50','--allow-nonloopback-webui','--apply'])
    steps=runtime_steps(args)
    assert steps[1][1][-4:]==['--model','q8','--model','qwen4'] and '--allow-nonloopback-webui' in steps[2][1]
    for key in ('q4-best-effort', 'q8-best-effort'):
        test = p.parse_args(base+['runtime','--subnet','172.30.42.0/24','--models',key,'--apply'])
        assert runtime_steps(test)[1][1][-2:] == ['--model',key]
        entry = {'model':SELECTION[key], 'think':'medium', 'options':{}}
        assert baseline_selection({ALIAS[key]:entry}) == [key]
        try: baseline_selection({ALIAS[key]:dict(entry, think='default')})
        except ValueError: pass
        else: raise AssertionError('Changed reasoning accepted')
    args.allow_nonloopback_webui=False
    try: runtime_steps(args)
    except ValueError: pass
    else: raise AssertionError('Nonlocal binding accepted')
    print('Runtime sequencing, model selection and external binding approval: PASS')
    args=p.parse_args(base+['finish','--apply'])
    mapping={ALIAS['q4']:{'model':SELECTION['q4']}}
    settings={'models':list(mapping),'ollama_port':11435}
    steps=finish_steps(args,settings,mapping)
    assert len(steps)==2 and 'check-local' in steps[0][1] and 'http://127.0.0.1:11435' in steps[0][1]
    assert '--reference-direct' in steps[-1][1]
    assert '--gamma' not in steps[-1][1]
    optional=p.parse_args(base+['finish','--apply','--gamma','--download'])
    extra=finish_steps(optional,settings,mapping)
    assert '--gamma' in extra[-1][1] and all('--gamma' not in c for _,c in extra[:-1])
    args.download=True;args.session_token=True;args.preserve_existing_providers=True
    steps=finish_steps(args,settings,mapping)
    assert len(steps)==3 and 'acquire' in steps[0][1] and '--apply' in steps[0][1]
    assert '--session-token' in steps[-1][1] and '--preserve-existing-providers' in steps[-1][1]
    try: finish_steps(args,dict(settings,models=['extra']),mapping)
    except ValueError: pass
    else: raise AssertionError('Registry drift accepted')
    print('Optional acquisition, identity gate, WebUI configuration and drift rejection: PASS')
    calls=[]
    def fail(command):
        calls.append(command)
        if len(calls)==2: raise subprocess.CalledProcessError(2,command)
    try: execute(steps,fail)
    except RuntimeError: pass
    else: raise AssertionError('Failed step ignored')
    assert len(calls)==2
    print('Failed stage prevents subsequent mutations: PASS')
    if repo is not None:
        verify_modules(repo)
        load(repo,"ollama-lan.py").selftest()
        # Run actual CLI parsers via --help, never an apply command.
        for name in ('preflight.py','install-runtime.py','activate-runtime.py','model-acquisition.py','configure-webui.py'):
            action={'preflight.py':'check','install-runtime.py':'apply','activate-runtime.py':'apply','configure-webui.py':'apply'}.get(name)
            cmd=module_command(repo,name,*([action] if action else []),'--help')
            subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=30)
        print('Actual module hashes and CLI parser smoke tests: PASS')
    print('INSTALLATION ORCHESTRATION SELFTEST: PASS (no live installation)')


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path)
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('selftest')
    r=sub.add_parser('runtime');r.add_argument('--apply',action='store_true',required=True)
    r.add_argument('--subnet',required=True);r.add_argument('--gpu',choices=('cpu','nvidia'),default='cpu')
    r.add_argument('--models',nargs='+',choices=tuple(SELECTION));r.add_argument('--webui-bind',default='127.0.0.1')
    r.add_argument('--webui-port',type=int,default=3000);r.add_argument('--ollama-port',type=int,default=11434);r.add_argument('--gateway-port',type=int,default=8090)
    r.add_argument('--allow-nonloopback-webui',action='store_true')
    f=sub.add_parser('finish');f.add_argument('--apply',action='store_true',required=True)
    f.add_argument('--gamma-gguf',type=Path,help='Import a local file with --gamma')
    f.add_argument('--gamma',action='store_true',help='Add Gamma R2 using an existing local Ollama tag')
    f.add_argument('--download',action='store_true');f.add_argument('--session-token',action='store_true')
    f.add_argument('--preserve-existing-providers',action='store_true')
    sub.add_parser('lan-check',allow_abbrev=False,help='Check a managed LAN listener on this host')
    stop=sub.add_parser('lan-disable',allow_abbrev=False,help='Remove a managed LAN listener')
    stop.add_argument('--apply',action='store_true',required=True)
    for action in ('lan-plan','lan-enable'):
        lan=sub.add_parser(action,allow_abbrev=False)
        if action=='lan-plan':
            lan.add_argument('--list-addresses',action='store_true',help='List active IPv4 addresses only')
        else:
            lan.add_argument('--apply',action='store_true',required=True)
        lan.add_argument('--listen',help='LAN IPv4 address assigned to the server')
        lan.add_argument('--interface',help='Select the device when an address is ambiguous')
        lan.add_argument('--allow',action='append',help='Client IPv4 address or CIDR, repeat as needed')
        lan.add_argument('--subnet',help='Airony Docker IPv4 network selected for runtime')
        lan.add_argument('--ollama-port',type=int,help='Loopback port from runtime (default 11434)')
        lan.add_argument('--lan-port',type=int,help='LAN port (defaults to the Ollama loopback port)')
    return p


def main():
    args=parser().parse_args()
    if args.action=='lan-plan':
        require(args.repo is not None and args.repo.is_absolute(), 'Use --repo with an absolute path')
        load(args.repo,'ollama-lan.py').main(args)
        return
    if args.action=='selftest': selftest(args.repo);return
    if args.action in ('lan-enable','lan-check','lan-disable'):
        require(args.repo is not None and args.repo.is_absolute(), 'Use --repo with an absolute path')
        require(os.geteuid()==0, 'Root required for managed LAN operations')
        os.umask(0o077)
        verify_modules(args.repo)
        load(args.repo,'ollama-lan.py').operate(args,load(args.repo,'activate-runtime.py'))
        return
    require(os.geteuid()==0 and args.apply,'Root and explicit --apply required')
    require(args.repo is not None,'Explicit --repo required')
    os.umask(0o077)
    verify_modules(args.repo)
    (runtime if args.action=='runtime' else finish)(args)


if __name__=='__main__':
    try: main()
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.SubprocessError,KeyboardInterrupt) as exc:
        # Do not dump application responses, secrets or full tracebacks.
        print('FAIL: '+str(exc) if isinstance(exc,(ValueError,RuntimeError)) else 'FAIL: '+type(exc).__name__+'; inspect local state',file=sys.stderr)
        sys.exit(1)
