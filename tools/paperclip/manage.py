"""Local Paperclip host. Only develop starts an execution-capable host. Never dispatches work."""
import contextlib, msvcrt, argparse, http.client, json, os, pathlib, shutil, subprocess, time, webbrowser

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HOME = ROOT.parent / 'KanaMemory-Local/projects/KanaMemory/paperclip'
HOST = '127.0.0.1'
PORT = 3100
BASE = f'http://{HOST}:{PORT}'
CONTROL = HOME/'control'
LIVE = CONTROL/'online.json'

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def read(file):
    return json.loads(file.read_text(encoding='utf-8'))

def api(path, data=None, method=None):
    require(path.startswith('/') and '://' not in path and '..' not in path, 'invalid path')
    conn=http.client.HTTPConnection(HOST, PORT, timeout=40)
    try:
        conn.request(method or ('GET' if data is None else 'POST'),'/api'+path,
            None if data is None else json.dumps(data,ensure_ascii=False).encode('utf-8'),
            {'Content-Type':'application/json','Accept':'application/json','Origin':BASE})
        response=conn.getresponse()
        raw=response.read()
        if response.status>=300:
            try:
                body=json.loads(raw)
                reason=str({k:body[k] for k in ('code','error','details') if k in body})[:380]
            except ValueError: reason='invalid response'
            raise RuntimeError((path,response.status,reason))
        return json.loads(raw) if raw else None
    finally:
        conn.close()

def check():
    require(HOME.resolve()==HOME and CONTROL.resolve()==CONTROL and LIVE.resolve()==LIVE,'redirected instance')
    state=read(LIVE)
    require(state['host']==HOST and state['port']==PORT and state['admission'] in ('closed','open') and not state['scheduler'],'wrong host policy')
    require(api('/health')['status']=='ok','service unavailable')
    if (CONTROL/'company.json').exists():
        c=read(CONTROL/'company.json')
        require(api('/companies/'+c['id'])['name']=='KanaMemory','wrong company')
    return state

HOST_STOP=CONTROL/'HOST-STOP'

def stop_requested():
    if HOST_STOP.exists():
        return True
    if LIVE.is_file():
        cmd=CONTROL/('action-'+str(read(LIVE)['pid']))
        return any(p.exists() and p.read_bytes().strip()!=b'backup' for p in (cmd,cmd.with_suffix('.tmp')))
    return False

@contextlib.contextmanager
def host_lock():
    require(CONTROL.resolve()==CONTROL,'redirected control')
    CONTROL.mkdir(exist_ok=True)
    with (CONTROL/'host.lock').open('a+b') as fp:
        fp.seek(0)
        msvcrt.locking(fp.fileno(),msvcrt.LK_NBLCK,1)
        try:
            yield
        finally:
            fp.seek(0)
            msvcrt.locking(fp.fileno(),msvcrt.LK_UNLCK,1)

def start(development=False,*,automatic=False):
    with host_lock():
        if automatic:
            flow=CONTROL/'continuous'
            require(development and LIVE.is_file() and read(LIVE)['admission']=='open'
                and not stop_requested() and not (flow/'STOP').exists(),'manual stop')
            permit=read(flow/'enabled.json')
            require(permit['scope']==['app','corelib'] and permit['company']==read(CONTROL/'company.json')['id'],'scope')
        state=_start(development,automatic)
        if development and not automatic:
            HOST_STOP.unlink(missing_ok=True)
        return state

def _start(development,automatic):
    require(HOME.resolve()==HOME and (HOME/'node_modules').resolve()==HOME/'node_modules','redirected runtime')
    require(read(HOME/'node_modules/@paperclipai/server/package.json')['version']=='2026.1221.0','Paperclip runtime missing or changed')
    try:
        current=check()
        require(not development or current['admission']=='open','Stop the closed host first')
        return current
    except (OSError, http.client.HTTPException): pass
    import socket
    with socket.socket() as s:
        s.bind((HOST,PORT))  # An occupied or unidentified listener never becomes the new instance.
    for node in (shutil.which('node'),pathlib.Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'):
        if node and pathlib.Path(node).is_file() and (24,11) <= tuple(map(int,subprocess.check_output([node,'-v'],text=True).strip()[1:].split('.')[:2])) < (25,0):
            break
    else: raise RuntimeError('Node.js 24.11+ required')
    with (HOME/'host.log').open('ab') as f:
        p=subprocess.Popen([node,HERE/'host.mjs']+(['--development'] if development else [])+(['--restore'] if automatic else []),cwd=HOME,stdin=subprocess.DEVNULL,stdout=f,stderr=f,
            env={k:v for k,v in os.environ.items() if k.upper() in
                 {'SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','PATH','USERNAME','SYSTEMDRIVE','USERPROFILE','OS','PROGRAMDATA','PROGRAMFILES','TEMP','TMP','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE'}},
            creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(960):
        require(p.poll() is None,'See private host.log')
        if LIVE.exists() and LIVE.stat().st_size and read(LIVE)['pid']==p.pid: return check()
        time.sleep(0.5)
    raise TimeoutError('Startup not confirmed. Inspect the local instance before retrying.')

def command(flag):
    with host_lock():
        return _command(flag)

def _command(flag):
    meta=check()
    if flag=='stop':
        with HOST_STOP.open('wb') as f:
            f.write(b'manual stop')
            f.flush()
            os.fsync(f.fileno())
    rcpt=CONTROL/'backup.json'
    old=rcpt.read_bytes() if rcpt.exists() else b''
    target=CONTROL/f"action-{meta['pid']}"
    with target.with_suffix('.tmp').open('x',encoding='ascii') as f: f.write(flag)
    target.with_suffix('.tmp').rename(target)
    for _ in range(240):
        time.sleep(.5)
        if flag=='stop' and not LIVE.exists():
            try: api('/health')
            except (OSError,http.client.HTTPException): return 'stopping'
        if flag=='backup' and rcpt.exists() and rcpt.stat().st_size and rcpt.read_bytes()!=old:
            v=read(rcpt)
            require((HOME/'backups'/v['file']).stat().st_size==v['size']>0,'incomplete backup')
            return v
    raise TimeoutError('No receipt. Check original action before retrying.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['open','start','status','stop','backup','develop'])
    op=parser.parse_args().action
    if op in ('stop','backup'):
        print(command(op))
    else:
        print(start(development=op=='develop') if op in ('open','start','develop') else check())
        if (CONTROL/'company.json').exists():
            c=read(CONTROL/'company.json')
            print(api('/companies/'+c['id']+'/stop-status'))
            link=BASE+'/'+c['issuePrefix']+'/issues/all'
        else: link=BASE
        print(link)
        if op=='open': webbrowser.open(link)
