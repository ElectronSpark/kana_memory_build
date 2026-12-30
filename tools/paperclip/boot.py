"""One login, one reconciliation. Never enables a disabled installation."""
import argparse, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import manage as m
from manage import require, read, CONTROL, HOME, LIVE
FLOW=CONTROL/'continuous'
REPORT=FLOW/'logon.json'

def policy(company):
    for path in (HOME,CONTROL,FLOW,LIVE,FLOW/'enabled.json',REPORT):
        require(path.resolve()==path, 'redirected')
    require(read(CONTROL/'company.json')['id']==company,'company')
    if m.stop_requested() or (FLOW/'STOP').exists() or not (FLOW/'enabled.json').is_file():
        return 'stopped'
    if not LIVE.is_file():
        return 'no_previous_host'
    meta=read(LIVE)
    if meta.get('admission')!='open':
        return 'admin_only'
    require(meta['host']==m.HOST and meta['port']==m.PORT and meta['scheduler'] is False
            and type(meta['pid']) is int and meta['pid']>0 and meta['started'],'descriptor')
    order=read(FLOW/'enabled.json')
    require(order.get('company')==company and order.get('scope')==['app','corelib'],'scope')
    db=HOME/'home/instances/kanamemory/db'
    require(db.resolve()==db and (db/'PG_VERSION').is_file(),'cluster')
    return 'enabled'

def runtime():
    # On interactive logon PATH usually does not contain the Windows Store package.
    node=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin'
    require((node/'node.exe').is_file(),'node')
    shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    packages=subprocess.check_output([shell,'-NoProfile','-NonInteractive','-Command',
        '[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-AppxPackage -Name OpenAI.Codex | Select-Object -ExpandProperty InstallLocation'],
        encoding='utf-8',timeout=30,creationflags=subprocess.CREATE_NO_WINDOW).splitlines()
    require(len(packages)==1 and Path(packages[0]).is_absolute(),'codex')
    codex=Path(packages[0])/'app/resources'
    require((codex/'codex.exe').is_file(),'codex')
    os.environ['PATH']=os.pathsep.join([str(node),str(codex),str(Path(sys.executable).parent),os.environ['PATH']])

def owner(meta):
    # A stale descriptor cannot authorize a different local listener.
    import ctypes
    from ctypes import wintypes
    lib=ctypes.WinDLL('iphlpapi')
    get=lib.GetExtendedTcpTable
    size=wintypes.DWORD(0)
    get(None,ctypes.byref(size),False,2,3,0) # AF_INET, TCP_TABLE_OWNER_PID_LISTENER
    buf=ctypes.create_string_buffer(size.value)
    require(get(buf,ctypes.byref(size),False,2,3,0)==0,'tcp')
    import struct, socket
    owners=[pid for _,addr,port,_,_,pid in struct.iter_unpack('<6I',buf.raw[4:4+24*struct.unpack_from('<I',buf)[0]])
            if socket.ntohs(port)==m.PORT and addr in (0,0x0100007f)]
    require(owners==[meta['pid']],'different_listener')

def step(f,company,inspect=False):
    p=policy(company)
    if p!='enabled':
        return p
    guard=(FLOW/'guard.lock').is_file() and f.locked('guard')
    worker=(FLOW/'worker.lock').is_file() and f.locked('worker')
    try:
        host=m.check()
    except ConnectionRefusedError:
        if guard or worker:
            return 'existing_supervisor'
        if inspect:
            return 'would_restore'
        runtime()
        require(policy(company)=='enabled','stopped')
        host=m.start(development=True,automatic=True)
    owner(host)
    require(host['admission']=='open' and f.CID==company,'host')
    permit=m.api(f.C+'/stop-status')
    if permit.get('companyStatus')!='active' or permit.get('emergencyStopped') is not False or permit.get('admissionBlocked') is not False:
        return 'company_stopped'
    if guard:
        return 'already_running' if worker else 'guard_owns_recovery'
    if inspect:
        return 'would_supervise'
    runtime()
    f.healthy()
    f.jobs() # validate the complete durable index before starting the guard
    if policy(company)!='enabled':
        return 'stopped'
    if f.locked('guard'):
        return 'already_running'
    proc=f.launch('guard')
    for _ in range(120):
        if f.locked('guard') and f.locked('worker'):
            return 'supervised'
        if not f.enabled():
            return 'stopped'
        require(proc.poll() is None,'guard')
        time.sleep(.25)
    return 'check_guard'

def run(company,inspect=False):
    p=policy(company)
    if p!='enabled':
        return p
    import continuous as f
    if inspect:
        return step(f,company,True)
    with f.one('launch'):
        return step(f,company)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['restore','inspect'])
    p.add_argument('--company',required=True)
    a=p.parse_args()
    inspect=a.action=='inspect'
    attempts=(0,) if inspect else (0,5,15,30,60,120)
    for attempt,wait in enumerate(attempts,1):
        if wait:
            time.sleep(wait)
        try:
            outcome=run(a.company,inspect)
            break
        except Exception as exc:
            outcome='check_'+type(exc).__name__
            # Unknown start outcomes must be inspected, not multiplied.
            if isinstance(exc,(TimeoutError,ValueError)):
                break
    msg=dict(result=outcome,attempts=attempt,at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
    if not inspect and FLOW.is_dir() and FLOW.resolve()==FLOW and REPORT.resolve()==REPORT:
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w',dir=FLOW,delete=False) as fp:
            json.dump(msg,fp)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(fp.name,REPORT)
    if sys.stdout:
        print(json.dumps(msg))
    return int(outcome.startswith('check_'))

if __name__=='__main__':
    sys.exit(main())
