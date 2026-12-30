"""Bind Paperclip's local_path sources to pre-created linked Git worktrees.
No workspace provisioning, branch switching, task dispatch or promotion here.
"""
from pathlib import Path
import hashlib, os, subprocess, uuid
from manage import ROOT, CONTROL, api, read, require

MAP=CONTROL/'worktrees-v1'
BASE=ROOT.parent/'KanaMemory-Workspaces'
AREAS=('development','review','integration')

def git(root,*args):
    p=subprocess.run(['git','--no-optional-locks','-C',str(root),*args],capture_output=True,timeout=15)
    require(p.returncode==0,'worktree unavailable')
    return p.stdout.decode('utf8').strip()

def path(repo,area):
    require(repo in ('app','corelib','builder') and area in AREAS,'unknown area')
    directory=BASE/area/repo
    require(directory.resolve(strict=True)==directory and (directory/'.git').is_file() and
            (directory/'.git').resolve()==directory/'.git','unknown worktree')
    return directory

def validate(repo,area,record):
    directory=path(repo,area)
    common=ROOT/repo/'.git'
    require(common.resolve(strict=True)==common and
        Path(git(directory,'rev-parse','--path-format=absolute','--git-common-dir'))==common and
        Path(git(directory,'rev-parse','--show-toplevel'))==directory,'wrong repo')
    actual=git(directory,'branch','--show-current')
    require(actual==('' if area=='review' else 'km/'+area),'wrong branch')
    if area=='review':
        require(git(directory,'rev-parse','HEAD')==record['base'],'review base changed')
    return directory

def config(repo):
    manifest=MAP/(repo+'.json')
    if not manifest.exists():
        require(not (MAP/(repo+'.active')).exists(),'missing workspace receipt')
        return None
    require(manifest.resolve()==manifest,'redirected receipt')
    rec=read(manifest)
    require(rec['schema']==1 and rec['repo']==repo and rec['project']==read(CONTROL/'register.json')['projects'][repo]
        and set(rec['ids'])=={'original',*AREAS} and len(set(rec['ids'].values()))==4 and
        all(str(uuid.UUID(v))==v for v in rec['ids'].values()),'worktree manifest mismatch')
    return rec

def check_rows(rec,rows):
    repo=rec['repo']
    require(len(rows)==4 and {x['id'] for x in rows}==set(rec['ids'].values()),'workspace count')
    for area,key in rec['ids'].items():
        row=next(x for x in rows if x['id']==key)
        root=ROOT/repo if area=='original' else path(repo,area)
        require(row['projectId']==rec['project'] and row['sourceType']=='local_path' and
            Path(row['cwd'])==root and root.resolve()==root and row['isPrimary']==(area==rec['primary'])
            and not any(row.get(k) for k in ('repoUrl','remoteWorkspaceRef','setupCommand','cleanupCommand')),
            'workspace mismatch')

def active(repo):
    rec=config(repo)
    if rec is None:return None
    check_rows(rec,api('/projects/'+rec['project']+'/workspaces'))
    for area in ('development','review'):
        validate(repo,area,rec)
    return rec

def pin(j,x):
    rec=active(j['lane'])
    if rec:
        require(x.get('projectWorkspaceId') in (None,rec['ids']['development']) and
            not any(x.get(k) for k in ('workspacePendingSelection','executionWorkspaceId','workspaceSelection')),
            'explicit workspace on issue')
        j['workspace']=rec

def source(j):
    rec=j.get('workspace')
    if rec is None:return ROOT/j['lane']
    require(rec==config(j['lane']),'workspace revision changed')
    return path(j['lane'],'development')

def admission(j,x):
    rec=active(j['lane'])
    require(j.get('workspace')==rec,'workspace not current')
    if not rec:return
    selected=rec['ids']['development']
    if x.get('projectWorkspaceId')==selected:return
    require(x['status'] in ('backlog','todo') and x.get('projectWorkspaceId') is None and
            x.get('workspaceBindingRevision',0)==0 and not x.get('executionWorkspaceId') and
            not x.get('workspacePendingSelection'),'workspace conflict')
    # Advisory on-demand author runs use adapterConfig.cwd. Pin the original
    # ticket as well, without invoking, assigning or changing its state.
    a='/issues/'+j['id']
    api(a,dict(projectWorkspaceId=selected),'PATCH')
    require(api(a)['projectWorkspaceId']==selected,'source not pinned')

def execution(j,run,review=False):
    rec=j.get('workspace')
    if not rec:return
    branch='review' if review else 'development'
    directory=validate(j['lane'],branch,rec)
    ctx=run['contextSnapshot'].get('paperclipWorkspace') or {}
    require(Path(ctx.get('cwd') or '')==directory,'unexpected execution path')

def review_fields(j):
    rec=j.get('workspace')
    return {'projectWorkspaceId':rec['ids']['review']} if rec else {}

def evidence(j,candidate=None):
    # Only the projection already authorized for blind review. Never put
    # author history, decisions, credentials or raw task data in Git.
    rec=j.get('workspace')
    if not rec:return candidate
    require(rec==config(j['lane']) and str(uuid.UUID(j['grant']))==j['grant'],'review slot')
    root=validate(j['lane'],'review',rec)
    out=root/'out/km-review'/j['grant']
    target=out/'candidate.txt'
    require(target.resolve()==target,'redirected candidate')
    if candidate is not None:
        data=candidate.encode('utf8')
        require(hashlib.sha256(data).hexdigest()==j['candidate'],'wrong candidate')
        rel=target.relative_to(root).as_posix()
        require(git(root,'check-ignore','--',rel)==rel,'review output must be ignored')
        out.mkdir(parents=True,exist_ok=True)
        if not target.exists():
            tmp=out/(uuid.uuid4().hex+'.tmp')
            with tmp.open('xb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            tmp.rename(target)  # Windows refuses to overwrite a competing file.
    require(target.resolve()==target and target.is_file() and target.stat().st_nlink==1,'candidate unavailable')
    data=target.read_bytes()
    require(hashlib.sha256(data).hexdigest()==j['candidate'],'review material mismatch')
    return data.decode('utf8')

