#!/usr/bin/env python3
"""Airony AIT: activate a verified fresh Docker deployment; never load models."""
import argparse
import copy
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import tempfile
import time
import types
import urllib.request

VERSION = '0.2'
INSTALLER_HASH = '7b473fb4400e0377226e2325fbbf3a931912a6d0f2defc8175b484e47103f0d0'
DOCKER = ('/usr/bin/docker', '--host', 'unix:///var/run/docker.sock')
SYSTEMCTL = '/usr/bin/systemctl'
UFW = '/usr/sbin/ufw'
UNITS = ('airony-backend.service', 'airony-gateway.service')
ROOT = Path('/')
PROBE = '''import json,sys,urllib.request,urllib.error,socket
key=sys.stdin.read().strip()
req=urllib.request.Request(sys.argv[1],headers={'Authorization':'Bearer '+key})
try:
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=4) as r:
        print(json.dumps({'status':r.status,'body':json.loads(r.read())}))
except urllib.error.HTTPError as e:
    print(json.dumps({'status':e.code}))
except (urllib.error.URLError,TimeoutError,ConnectionError,socket.timeout):
    print(json.dumps({'status':'unreachable'}))
'''


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, input=None, timeout=60):
    # No inherited Docker context, Compose overrides, proxies or Python paths.
    env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root',
           'LANG': 'C', 'LC_ALL': 'C'}
    result = subprocess.run(args, input=input, text=True, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, check=False)
    require(result.returncode == 0, f'Command failed ({result.returncode}): {args[0]} {args[1] if len(args)>1 else ""}')
    return result.stdout.strip()


def load_installer(repo):
    path = repo / 'deploy/install-runtime.py'
    require(path.is_file() and not path.is_symlink(), 'Missing or unsafe installer')
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == INSTALLER_HASH, 'Installer integrity mismatch')
    module = types.ModuleType('airony_install_runtime')
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module, module.load_modules(repo)


def read_owned(path, uid, gid, mode):
    for directory in path.parents:
        s = directory.lstat()
        require(stat.S_ISDIR(s.st_mode), f'Unsafe directory: {directory}')
        require(s.st_uid == uid and not s.st_mode & 0o022, f'Unsafe directory ownership or mode: {directory}')
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == uid and s.st_gid == gid
            and stat.S_IMODE(s.st_mode) == mode and s.st_nlink == 1,
            f'Unexpected file ownership or mode: {path}')
    return path.read_bytes()


def plan_settings(bundle):
    plan = bundle['plan.json']
    compose = bundle['compose.json']
    gw = bundle['gateway-config.json']
    net = ipaddress.IPv4Network(plan['subnet'], strict=True)
    host, webport, target = compose['services']['open-webui']['ports'][0].split(':')
    local, ollport, olltarget = compose['services']['ollama']['ports'][0].split(':')
    require(local == '127.0.0.1' and target == '8080' and olltarget == '11434', 'Unexpected port bindings')
    require(gw['listen_host'] == str(net.network_address + 1) and
            gw['allowed_clients'] == [str(net.network_address + 2)], 'Unexpected Gateway network')
    require(gw['models'] == bundle['backend-config.json']['models'] == plan['models'], 'Model alias mismatch')
    require(gw['api_key_file'] == 'api.key', 'Unexpected key path')
    return {'subnet': str(net), 'gateway': gw['listen_host'], 'webui_ip': gw['allowed_clients'][0],
            'ollama_ip': str(net.network_address+3), 'gateway_port': gw['listen_port'],
            'webui_bind': host, 'webui_port': int(webport), 'ollama_port': int(ollport),
            'executor_image_id': plan['executor_image_id'], 'models': sorted(gw['models']), 'gpu': plan['gpu']}


REGISTRY_PATH = 'opt/airony/deployment/model-registrations.json'
INTEGRATION_HASH = '6cc4e8b9990951a0d11797bcec576e89842d3ebde8ef8d125fe110cf7b86de9c'


def load_integration(repo):
    path = repo / 'deploy/model-integration.py'
    require(path.is_file() and not path.is_symlink(), 'Missing model planner')
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == INTEGRATION_HASH, 'Model planner integrity mismatch')
    mod = types.ModuleType('airony_model_integration')
    exec(compile(raw, str(path), 'exec'), mod.__dict__)
    return mod


def overlay_baseline(bundle, journal, integration):
    # Preserve installation plan; authorize only additive model entries.
    baseline = copy.deepcopy(bundle)
    initial = bundle['plan.json']['models']
    b = bundle['backend-config.json']['models']
    g = bundle['gateway-config.json']['models']
    require(isinstance(journal, dict) and set(journal) == {'schema','registrations'}
            and journal['schema'] == 1 and isinstance(journal['registrations'], dict), 'Invalid registration journal')
    expected = copy.deepcopy(initial)
    for alias, row in sorted(journal['registrations'].items()):
        require(isinstance(row, dict) and set(row) == {'model','digest','alias','capabilities','entry','classification','functional_validation'}, 'Invalid registration record')
        name = row['model']
        require(integration.valid_name(name) and row['alias'] == alias and alias not in expected, 'Invalid or conflicting added alias')
        d = integration.digest(row['digest'])
        caps = row['capabilities']
        require(isinstance(caps,list) and all(isinstance(x,str) for x in caps) and caps == sorted(set(caps)) and 'tools' in caps, 'Invalid model capabilities')
        ref = integration.REFERENCE.get(name)
        if ref:
            require(d == ref[2], 'Added reference digest mismatch')
            wanted, think = ref[:2]
        else:
            slug = re.sub(r'[^a-z0-9]+','-',name.lower()).strip('-')[:80].rstrip('-')
            wanted, think = f'airony-{slug}-{hashlib.sha256(name.encode()).hexdigest()[:12]}-pytools', 'default'
        require(alias == wanted and row['entry'] == {'model':name,'think':think,'options':integration.model_options(name)}
                and row['classification'] == ('REFERENCE_IDENTITY' if ref else 'UNVALIDATED_TOOL_CAPABLE')
                and row['functional_validation'] == 'REQUIRED', 'Unexpected added model settings')
        require(not any(x['model'] == name for x in expected.values()), 'Duplicate underlying model')
        expected[alias] = row['entry']
    require(b == g == expected, 'Installed model registries differ from authorized additions')
    for filename in ('backend-config.json','gateway-config.json'):
        baseline[filename]['models'] = copy.deepcopy(initial)
    return baseline


def verify_install(repo, installer, modules, root=ROOT):
    a, p = modules['assembly'], modules['planner']
    installer.verify_reference(repo, modules)
    b, g = (pwd.getpwnam(n) for n in ('airony-backend','airony-gateway'))
    ipc = grp.getgrnam('airony-ipc').gr_gid
    for account, expected in ((b, {'docker','airony-ipc','airony-backend'}),
                              (g, {'airony-ipc','airony-gateway'})):
        require(account.pw_uid > 0 and account.pw_shell == '/usr/sbin/nologin' and
                {grp.getgrgid(x).gr_name for x in os.getgrouplist(account.pw_name,account.pw_gid)} == expected,
                'Unexpected service account')
    require(b.pw_uid != g.pw_uid, 'Service UID collision')
    configdir = root/'etc/airony'
    s = configdir.lstat()
    require(stat.S_ISDIR(s.st_mode) and (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode)) == (0,g.pw_gid,0o750), 'Gateway directory mismatch')
    raw = {name:read_owned(root/dest,0,g.pw_gid if name=='gateway-config.json' else 0,
                          0o640 if name=='gateway-config.json' else 0o644) for name,dest in a.PLAN_MAP.items()}
    bundle = {name:json.loads(data) for name,data in raw.items()}
    journal_path = root / REGISTRY_PATH
    if os.path.lexists(journal_path):
        journal = json.loads(read_owned(journal_path,0,0,0o600))
    else:
        journal = {'schema':1,'registrations':{}}
    baseline = overlay_baseline(bundle,journal,load_integration(repo))
    raw = {name:json.dumps(data,allow_nan=False).encode() for name,data in baseline.items()}
    # Reuse semantic regeneration from AIT-06 instead of trusting installed JSON blindly.
    with tempfile.TemporaryDirectory(prefix='airony-activation-') as temp:
        plan = Path(temp)/'plan'
        plan.mkdir()
        for name,data in raw.items():
            (plan/name).write_bytes(data)
        (plan/'SHA256SUMS').write_text(''.join(f'{a.sha(raw[n])}  {n}\n' for n in sorted(raw)))
        a.verified_plan(repo, plan, p)
    for source, expected in a.SOURCES.items():
        require(a.sha(read_owned(root/a.source_destination(source),0,0,0o644)) == expected,
                f'Installed source mismatch: {source}')
    require(bundle['plan.json']['gateway_uid'] == g.pw_uid, 'Installed gateway UID mismatch')
    key = read_owned(root/'etc/airony/api.key',0,g.pw_gid,0o640).decode().strip()
    require(re.fullmatch(r'[0-9a-f]{64}',key) is not None, 'Unexpected API key format')
    settings = plan_settings(baseline)
    settings['models'] = sorted(bundle['backend-config.json']['models'])
    return settings, key, b, ipc


def firewall_ready(status):
    require(re.search(r'^Status: active\s*$',status,re.M) is not None and
            re.search(r'^Default: deny \(incoming\)',status,re.M) is not None,
            'UFW must already be active with default deny incoming; preserve administrative access manually')


def bridge_name(network, settings):
    require(network['Name']=='airony_airony' and network['Driver']=='bridge' and
            network['Labels'].get('com.docker.compose.project')=='airony' and
            network['IPAM']['Config']==[{'Subnet':settings['subnet'],'Gateway':settings['gateway']}],
            'Unexpected Compose network')
    name = (network.get('Options') or {}).get('com.docker.network.bridge.name') or 'br-'+network['Id'][:12]
    require(re.fullmatch(r'[A-Za-z0-9_.-]{1,15}',name) is not None, 'Invalid bridge name')
    return name


def firewall_rules(settings, bridge):
    common = ('to',settings['gateway'],'port',str(settings['gateway_port']),'proto','tcp')
    return [(UFW,'insert','1','deny','in','from','any',*common),
            (UFW,'insert','1','allow','in','on',bridge,'from',settings['webui_ip'],*common)]


def compose_cmd(*args):
    return (*DOCKER,'compose','--env-file','/dev/null','--project-name','airony',
            '-f','/opt/airony/deployment/compose.json',*args)


def check_bindings(container, name, settings, image_id):
    host, published, target, ip = (settings['webui_bind'],settings['webui_port'],'8080/tcp',settings['webui_ip']) if name=='open-webui' else ('127.0.0.1',settings['ollama_port'],'11434/tcp',settings['ollama_ip'])
    require(container['Image']==image_id and container['State']['Running'], 'Container image/state mismatch: '+name)
    require(container['NetworkSettings']['Ports']=={target:[{'HostIp':host,'HostPort':str(published)}]}, 'Published ports mismatch: '+name)
    networks = container['NetworkSettings']['Networks']
    require(set(networks)=={'airony_airony'} and networks['airony_airony']['IPAddress']==ip, 'Container network mismatch: '+name)


def check_auth(good,bad,other,models):
    require(good['status']==200 and sorted(x['id'] for x in good['body']['data'])==models, 'Authorized Gateway model list mismatch')
    require(bad['status']==401, 'Invalid API key not rejected with HTTP 401')
    require(other['status'] in (401,403,'unreachable'), 'Unexpected access from unauthorized container')


def http_json(url, deadline=120):
    until = time.monotonic()+deadline
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while True:
        try:
            with opener.open(url,timeout=3) as r:
                return json.loads(r.read())
        except (OSError,ValueError):
            if time.monotonic()>=until:
                raise ValueError('HTTP readiness timeout: '+url) from None
            time.sleep(2)


def activate(args):
    require(os.geteuid()==0 and args.activate, 'Explicit --activate and root required')
    os.umask(0o077)
    installer, modules = load_installer(args.repo)
    s,key,backend,ipc = verify_install(args.repo,installer,modules)
    require(s['webui_bind']=='127.0.0.1' or args.allow_nonloopback_webui,
            'Non-loopback WebUI publication requires explicit approval; Docker ports can bypass UFW')
    firewall_ready(run(UFW,'status','verbose'))
    run(SYSTEMCTL,'daemon-reload')
    for unit in UNITS:
        state = run(SYSTEMCTL,'show',unit,'--property=ActiveState','--value')
        require(state=='inactive', 'Service not inactive: '+unit)
        require(run(SYSTEMCTL,'show',unit,'--property=UnitFileState','--value') in ('','disabled'),
                'Service already enabled or not a fresh unit: '+unit)
    for command in (('ps','-aq'),('volume','ls','-q'),('network','ls','-q')):
        require(not run(*DOCKER,*command,'--filter','label=com.docker.compose.project=airony'), 'Existing Airony Compose resources')
    for kind,cmd,names in (('container',('ps','-a','--format','{{.Names}}'),{'airony-ollama-1','airony-open-webui-1'}),
                           ('volume',('volume','ls','--format','{{.Name}}'),{'airony_ollama_data','airony_open_webui_data'}),
                           ('network',('network','ls','--format','{{.Name}}'),{'airony_airony'})):
        require(not set(run(*DOCKER,*cmd).splitlines()) & names, 'Existing '+kind+' name')
    # Recheck fresh network/port conflicts without treating AIT-07 files/accounts as conflicts.
    pf = modules['preflight']
    state = pf.collect(s['gpu'])
    state['paths'],state['users'],state['groups'] = [],[],[]
    report = pf.evaluate(state,subnet=s['subnet'],bind=s['webui_bind'],ports=(s['webui_port'],s['ollama_port'],s['gateway_port']),gpu=s['gpu'])
    require(report['status']=='PASS', 'Activation preflight blocked: '+str(report['blockers']))
    images = modules['images']
    def image_inspect(ref):
        return json.loads(run(*DOCKER,'image','inspect',ref))[0]
    ids = {name:images.validate_image(image_inspect(ref),expected,ref)['image_id'] for name,(ref,expected) in images.RUNTIME.items()}
    images.validate_image(image_inspect(s['executor_image_id']),s['executor_image_id'],executor=True)
    started = False
    enable_attempted = False
    try:
        run(*compose_cmd('create','--no-build','--pull','never'),timeout=180)
        network=json.loads(run(*DOCKER,'network','inspect','airony_airony'))[0]
        bridge=bridge_name(network,s)
        addresses=json.loads(run('/usr/sbin/ip','-j','-4','addr','show','dev',bridge))
        require(any(a['local']==s['gateway'] for i in addresses for a in i.get('addr_info',[])), 'Gateway bridge IP missing')
        for rule in firewall_rules(s,bridge):
            run(*rule)
        firewall_ready(run(UFW,'status','verbose'))
        print('Gateway firewall rules installed; existing UFW policy retained',flush=True)
        started=True
        run(*compose_cmd('start'),timeout=180)
        containers={name:run(*compose_cmd('ps','-q',name)) for name in ids}
        for name,cid in containers.items():
            require(re.fullmatch(r'[0-9a-f]{64}',cid) is not None,'Unexpected container identity')
            check_bindings(json.loads(run(*DOCKER,'inspect',cid))[0],name,s,ids[name])
        require(http_json(f"http://127.0.0.1:{s['ollama_port']}/api/version")['version']=='0.40.21','Ollama version mismatch')
        require(http_json(f"http://{s['webui_bind']}:{s['webui_port']}/health",300).get('status') is True,'WebUI health mismatch')
        run('/usr/bin/systemd-tmpfiles','--create','/etc/tmpfiles.d/airony.conf')
        d=Path('/run/airony').lstat()
        require(stat.S_ISDIR(d.st_mode) and (d.st_uid,d.st_gid,stat.S_IMODE(d.st_mode))==(backend.pw_uid,ipc,0o2750),'IPC directory mismatch')
        for unit in UNITS:
            run(SYSTEMCTL,'start',unit)
        sock=Path('/run/airony/backend.sock')
        until=time.monotonic()+30
        while not sock.exists() and time.monotonic()<until:
            time.sleep(0.25)
        st=sock.lstat()
        require(stat.S_ISSOCK(st.st_mode) and (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(backend.pw_uid,ipc,0o660),'IPC socket mismatch')
        url=f"http://{s['gateway']}:{s['gateway_port']}/v1/models"
        def webui_probe(token):
            return json.loads(run(*DOCKER,'exec','-i',containers['open-webui'],'python3','-c',PROBE,url,input=token+'\n'))
        until=time.monotonic()+30
        good=webui_probe(key)
        while good['status']=='unreachable' and time.monotonic()<until:
            time.sleep(1);good=webui_probe(key)
        bad=webui_probe('invalid-test-key')
        other=json.loads(run(*DOCKER,'run','--rm','-i','--pull','never','--network','container:'+containers['ollama'],
            '--cap-drop','ALL','--security-opt','no-new-privileges','--read-only','--memory','128m','--pids-limit','32',
            '--entrypoint','python3',s['executor_image_id'],'-c',PROBE,url,input=key+'\n'))
        check_auth(good,bad,other,s['models'])
        require(http_json(f"http://127.0.0.1:{s['ollama_port']}/api/ps")['models']==[],'Unexpected loaded model')
        for unit in UNITS:
            require(run(SYSTEMCTL,'is-active',unit)=='active','Inactive Airony service')
        enable_attempted = True
        run(SYSTEMCTL,'enable',*UNITS)
        for unit in UNITS:
            require(run(SYSTEMCTL,'is-enabled',unit)=='enabled','Service not enabled')
        print(json.dumps({'version':VERSION,'status':'ACTIVATED','bridge':bridge,'models':s['models'],
            'authorized_status':good['status'],'invalid_key_status':bad['status'],'unauthorized_status':other['status'],
            'model_inference':'NOT TESTED','webui_registration':'PENDING','reboot':'NOT TESTED'},indent=2))
    except BaseException:
        if started:
            cleanup = [(SYSTEMCTL,'stop',*reversed(UNITS)),compose_cmd('stop')]
            if enable_attempted:
                cleanup.insert(0,(SYSTEMCTL,'disable',*UNITS))
            for command in cleanup:
                try: run(*command,timeout=180)
                except Exception: print('WARNING: cleanup command failed; inspect target manually',flush=True)
        print('Activation failed; no resources deleted and UFW rules retained for review. Do not rerun blindly.',flush=True)
        raise


def selftest(repo=None):
    if repo is not None:
        installer,m=load_installer(repo)
        installer.verify_reference(repo,m)
        bundle=m['planner'].generate(repo,subnet='172.30.42.0/24',gateway_uid=1234,executor_image_id='sha256:'+'a'*64)
        s=plan_settings(bundle)
    else:
        s={'subnet':'172.30.42.0/24','gateway':'172.30.42.1','webui_ip':'172.30.42.2','ollama_ip':'172.30.42.3','gateway_port':8090,'webui_bind':'127.0.0.1','webui_port':3000,'ollama_port':11434,'models':['qwen3.8-q4-pytools']}
    def reject(fn):
        try: fn()
        except ValueError: return
        raise AssertionError('Invalid input accepted')
    firewall_ready('Status: active\nDefault: deny (incoming), allow (outgoing), deny (routed)')
    reject(lambda:firewall_ready('Status: inactive'))
    reject(lambda:firewall_ready('Status: active\nDefault: allow (incoming)'))
    n={'Name':'airony_airony','Driver':'bridge','Labels':{'com.docker.compose.project':'airony'},'Id':'a'*64,'IPAM':{'Config':[{'Subnet':s['subnet'],'Gateway':s['gateway']}]}}
    bridge=bridge_name(n,s)
    rules=firewall_rules(s,bridge)
    assert rules[0][1:5]==('insert','1','deny','in') and rules[1][1:9]==('insert','1','allow','in','on',bridge,'from',s['webui_ip'])
    assert rules[0][-6:]==rules[1][-6:]
    reject(lambda:bridge_name(dict(n,Driver='host'),s))
    print('Network identity, narrow firewall rules and inactive/permissive UFW rejection: PASS')
    c={'Image':'id','State':{'Running':True},'NetworkSettings':{'Ports':{'11434/tcp':[{'HostIp':'127.0.0.1','HostPort':str(s['ollama_port'])}]},'Networks':{'airony_airony':{'IPAddress':s['ollama_ip']}}}}
    check_bindings(c,'ollama',s,'id')
    c['NetworkSettings']['Ports']['11434/tcp'][0]['HostIp']='0.0.0.0'
    reject(lambda:check_bindings(c,'ollama',s,'id'))
    good={'status':200,'body':{'data':[{'id':x} for x in s['models']]}}
    check_auth(good,{'status':401},{'status':'unreachable'},s['models'])
    reject(lambda:check_auth(good,{'status':200},{'status':'unreachable'},s['models']))
    reject(lambda:check_auth(good,{'status':401},good,s['models']))
    reject(lambda:check_auth({'status':200,'body':{'data':[]}}, {'status':401},{'status':403},s['models']))
    print('Container binding and positive/negative authorization result validation: PASS')
    print('ACTIVATION SELFTEST: PASS (no system changes or live service tests)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    t=sub.add_parser('selftest');t.add_argument('--repo',type=Path)
    a=sub.add_parser('apply');a.add_argument('--repo',type=Path,required=True)
    a.add_argument('--activate',action='store_true',required=True)
    a.add_argument('--allow-nonloopback-webui',action='store_true')
    args=p.parse_args()
    if args.action=='selftest': selftest(args.repo)
    else:
        require(args.repo.is_absolute(),'Repository path must be absolute')
        activate(args)


if __name__=='__main__':
    try: main()
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as e:
        raise SystemExit(f'FAIL: {type(e).__name__}: {e}') from None
