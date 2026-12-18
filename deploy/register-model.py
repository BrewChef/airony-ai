#!/usr/bin/env python3
"""Add an installed Ollama model to Airony; run during an exclusive maintenance window.
No model downloads, parameter tuning or inference. Configuration changes require root.
WebUI configuration is separate from the runtime transaction and is retryable.
"""
import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import types

VERSION = '0.1'
HASHES = {
    'activate-runtime.py': 'a130af2058104800a04c7f90f3bcecc22637609381722f18327eb5bcd32f0af7',
    'configure-webui.py': 'a655ee5290966ab1a85469fbd7cfb49d2a885ff709f568f0fff5b3329c3f801a',
    'model-integration.py': '6cc4e8b9990951a0d11797bcec576e89842d3ebde8ef8d125fe110cf7b86de9c',
}
BACKEND = Path('/opt/airony/backend/backend-config.json')
GATEWAY = Path('/etc/airony/gateway-config.json')
PLAN = Path('/opt/airony/deployment/plan.json')
JOURNAL = Path('/opt/airony/deployment/model-registrations.json')


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def load(repo, name):
    path = repo/'deploy'/name
    require(path.is_file() and not path.is_symlink(), 'Missing or unsafe module: '+name)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==HASHES[name], 'Module hash mismatch: '+name)
    mod = types.ModuleType('airony_'+name.replace('-','_').replace('.py',''))
    mod.__file__ = str(path)
    exec(compile(raw,str(path),'exec'),mod.__dict__)
    return mod


def encode(obj):
    return (json.dumps(obj,indent=2,allow_nan=False)+'\n').encode()


def read_file(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1, 'Unsafe file: '+path.name)
    return path.read_bytes(),stat.S_IMODE(s.st_mode),s.st_uid,s.st_gid


def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def replace_file(path, snapshot):
    if snapshot is None:
        if os.path.lexists(path):
            read_file(path)
            path.unlink()
            sync_dir(path.parent)
        return
    raw,mode,uid,gid=snapshot
    fd,name=tempfile.mkstemp(prefix='.airony-model-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw); f.flush()
            os.fchown(f.fileno(),uid,gid); os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
        os.replace(name,path)
        sync_dir(path.parent)
        require(read_file(path)==snapshot,'Post-write verification failed: '+path.name)
    finally:
        if os.path.lexists(name): os.unlink(name)


def transaction(old,new,stop,start,verify_new,verify_old):
    """Restore previous files and service state on a caught runtime failure.
    No claim of crash/power-loss atomicity across multiple files.
    """
    require(set(old)==set(new),'Transaction path mismatch')
    for path,snapshot in old.items():
        require((read_file(path) if os.path.lexists(path) else None)==snapshot,
                'Concurrent configuration change: '+path.name)
    try:
        stop()
        for path,snapshot in new.items(): replace_file(path,snapshot)
        start()
        verify_new()
    except (Exception,KeyboardInterrupt):
        try:
            stop()
            for path,snapshot in old.items(): replace_file(path,snapshot)
            start()
            verify_old()
        except (Exception,KeyboardInterrupt):
            raise RuntimeError('Runtime rollback failed; manual recovery required') from None
        raise RuntimeError('Registration failed; previous runtime restored and verified') from None


def plan_update(activator,integration,bundle,journal,selected):
    activator.overlay_baseline(bundle,journal,integration)
    b,g,changed=integration.plan_registration(bundle['backend-config.json'],bundle['gateway-config.json'],selected)
    result=copy.deepcopy(journal)
    prior=result['registrations'].get(selected['alias'])
    if prior is not None:
        require(prior==selected,'Previously registered model metadata or digest changed; review required')
    if changed: result['registrations'][selected['alias']]=copy.deepcopy(selected)
    candidate=copy.deepcopy(bundle)
    candidate['backend-config.json']=b;candidate['gateway-config.json']=g
    activator.overlay_baseline(candidate,result,integration)
    return b,g,result,changed


def probe(a,s,key,aliases):
    for unit in a.UNITS:
        require(a.run(a.SYSTEMCTL,'is-active',unit)=='active','Service not active: '+unit)
    url=f"http://{s['gateway']}:{s['gateway_port']}/v1/models"
    def request(token):
        return json.loads(a.run(*a.DOCKER,'exec','-i','airony-open-webui-1','python3','-c',a.PROBE,url,input=token+'\n'))
    deadline=time.monotonic()+30
    good=request(key)
    while good['status']=='unreachable' and time.monotonic()<deadline:
        time.sleep(0.5);good=request(key)
    require(good['status']==200 and sorted(x['id'] for x in good['body']['data'])==sorted(aliases),'Gateway catalog mismatch')
    require(request('invalid-test-key')['status']==401,'Invalid key was not rejected')


def apply(args,a,w,m):
    require(os.geteuid()==0 and args.apply,'Root and explicit --apply required')
    os.umask(0o077)
    lock=Path('/run/lock/airony-model-registration.lock')
    fd=os.open(lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==1,'Unsafe registration lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        settings,key=w.local_settings(args.repo)
        installer,modules=a.load_installer(args.repo)
        api=m.API('http://127.0.0.1:'+str(settings['ollama_port']))
        require(api.request('/api/version').get('version')=='0.40.21','Unvalidated Ollama version')
        selected=m.inspect(api,args.model)
        old={p:read_file(p) if os.path.lexists(p) else None for p in (BACKEND,GATEWAY,JOURNAL)}
        bundle={'plan.json':json.loads(PLAN.read_bytes()),'backend-config.json':json.loads(old[BACKEND][0]),'gateway-config.json':json.loads(old[GATEWAY][0])}
        journal=json.loads(old[JOURNAL][0]) if old[JOURNAL] else {'schema':1,'registrations':{}}
        for row in journal['registrations'].values():
            require(m.inspect(api,row['model'])==row,'Existing registered model changed; review required')
        b,g,j,changed=plan_update(a,m,bundle,journal,selected)
        probe(a,settings,key,settings['models'])
        # Establish administrator session and detect provider/profile conflicts before runtime changes.
        web=None;desired=[]
        url=f"http://{settings['gateway']}:{settings['gateway_port']}/v1"
        if not args.runtime_only:
            web=w.Api('http://'+settings['webui_bind']+':'+str(settings['webui_port']))
            w.authenticate(web,args.session_token)
            w.merge_provider(w.valid_config(web.request('/openai/config')),url,key,args.preserve_existing_providers)
            desired=[w.profile(selected['alias'])]
            existing=w.get_profile(web,selected['alias'])
            if existing is not None: w.verify_profile(existing,desired[0])
        require(m.inspect(api,args.model)==selected,'Selected model changed before registration')
        if changed:
            new={BACKEND:(encode(b),*old[BACKEND][1:]),GATEWAY:(encode(g),*old[GATEWAY][1:]),JOURNAL:(encode(j),0o600,0,0)}
            def stop():
                for unit in reversed(a.UNITS): a.run(a.SYSTEMCTL,'stop',unit)
            def start():
                for unit in a.UNITS: a.run(a.SYSTEMCTL,'start',unit)
            def verify(aliases):
                actual,actual_key,_,_=a.verify_install(args.repo,installer,modules)
                require(actual['models']==sorted(aliases) and actual_key==key,'Installed runtime mismatch')
                probe(a,actual,actual_key,aliases)
            transaction(old,new,stop,start,lambda:verify(b['models']),lambda:verify(settings['models']))
        print(json.dumps({'runtime':'PASS','changed':changed,'model':selected['model'],'alias':selected['alias'],'digest':selected['digest'],'functional_validation':'REQUIRED'}),flush=True)
        if web is not None:
            # If WebUI fails, leave valid runtime registered; repeat same command to finish.
            try:
                result=w.configure(web,url,key,sorted(b['models']),desired,args.preserve_existing_providers)
            except (Exception,KeyboardInterrupt):
                raise RuntimeError('Runtime registered; WebUI incomplete. Review and repeat same model command.') from None
            print(json.dumps({'webui':result},indent=2))
        else: print('WebUI: NOT CONFIGURED (--runtime-only)')
    finally: os.close(fd)


def selftest(a,w,m):
    model='local/example:latest'; alias='airony-local-example-latest-'+hashlib.sha256(model.encode()).hexdigest()[:12]+'-pytools'
    selected={'model':model,'digest':'a'*64,'alias':alias,'capabilities':['completion','tools'],'entry':{'model':model,'think':'default','options':{}},'classification':'UNVALIDATED_TOOL_CAPABLE','functional_validation':'REQUIRED'}
    initial={'qwen3.8-q4-pytools':{'model':'qwen3.8:27b','think':'default','options':{'num_ctx':65536}}}
    base={'plan.json':{'models':initial},'backend-config.json':{'models':copy.deepcopy(initial),'allowed_peer_uid':1234},'gateway-config.json':{'models':copy.deepcopy(initial),'allowed_clients':['172.30.42.2']}}
    empty={'schema':1,'registrations':{}}
    b,g,j,changed=plan_update(a,m,base,empty,selected)
    assert changed and base['backend-config.json']['models']==initial
    after=copy.deepcopy(base);after['backend-config.json']=b;after['gateway-config.json']=g
    assert a.overlay_baseline(after,j,m)==base
    assert plan_update(a,m,after,j,selected)==(b,g,j,False)
    def reject(fn):
        try: fn()
        except (ValueError,RuntimeError): return
        raise AssertionError('Expected refusal')
    reject(lambda:a.overlay_baseline(after,empty,m))
    bad=copy.deepcopy(j);bad['registrations'][alias]['entry']['think']='high'
    reject(lambda:a.overlay_baseline(after,bad,m))
    tampered=copy.deepcopy(after);tampered['gateway-config.json']['allowed_clients']=['0.0.0.0']
    assert a.overlay_baseline(tampered,j,m)!=base # regeneration must still reject changed security settings
    reject(lambda:plan_update(a,m,after,j,dict(selected,digest='b'*64)))
    print('Additive overlay, immutable baseline, digest drift and unauthorized registry rejection: PASS')
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'backend';q=Path(d)/'gateway';r=Path(d)/'journal'
        meta=(0o600,os.getuid(),os.getgid())
        old={p:(b'old-b',*meta),q:(b'old-g',*meta),r:None}
        new={p:(b'new-b',*meta),q:(b'new-g',*meta),r:(b'journal',*meta)}
        for path,snapshot in old.items():replace_file(path,snapshot)
        state=['active']
        def stop(): state[0]='inactive'
        def start(): state[0]='active'
        def check(snap):
            assert state[0]=='active'
            assert all((read_file(x) if x.exists() else None)==v for x,v in snap.items())
        def fail():raise ValueError('synthetic postflight failure')
        reject(lambda:transaction(old,new,stop,start,fail,lambda:check(old)))
        check(old)
        transaction(old,new,stop,start,lambda:check(new),lambda:check(old))
        check(new)
        reject(lambda:transaction(old,new,stop,start,lambda:None,lambda:None))
    print('Atomic per-file writes, verified rollback on simulated failure, concurrent drift refusal: PASS')
    cfg=dict(zip(w.FIELDS,(True,[],[],{})))
    fake=w.FakeApi(cfg,sorted(b['models']))
    result=w.configure(fake,'http://172.30.42.1:8090/v1','a'*64,sorted(b['models']),[w.profile(alias)])
    assert result['profiles_created']==1
    assert w.configure(fake,'http://172.30.42.1:8090/v1','a'*64,sorted(b['models']),[w.profile(alias)])['profiles_created']==0
    print('Mocked WebUI registration and retry: PASS')
    print('MODEL REGISTRATION SELFTEST: PASS (no live changes)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,default=Path(__file__).resolve().parent.parent)
    s=p.add_subparsers(dest='action',required=True)
    s.add_parser('selftest')
    a=s.add_parser('integrate');a.add_argument('model');a.add_argument('--apply',action='store_true',required=True)
    a.add_argument('--runtime-only',action='store_true');a.add_argument('--session-token',action='store_true');a.add_argument('--preserve-existing-providers',action='store_true')
    args=p.parse_args()
    try:
        require(args.repo.is_absolute(),'Repository path must be absolute')
        mods=[load(args.repo,n) for n in HASHES]
        if args.action=='selftest': selftest(*mods)
        else: apply(args,*mods)
    except (Exception,KeyboardInterrupt) as e:
        # HTTP response bodies and credentials are never printed.
        print('FAIL: '+(str(e) if isinstance(e,(ValueError,RuntimeError)) else type(e).__name__),file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':sys.exit(main())
