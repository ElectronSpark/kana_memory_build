"""Local, permanently paused document board. Only paths below the sibling private root are writable."""
import argparse, datetime, hashlib, hmac, json, os, re, secrets, sqlite3, subprocess, sys
import tempfile, webbrowser, importlib.util
from pathlib import Path, PurePosixPath
from contextlib import contextmanager, closing
from http.server import HTTPServer, BaseHTTPRequestHandler

HERE = Path(__file__).resolve().parent
# The official command uses -I -S. Resolve our sibling without changing sys.path.
_doc_spec = importlib.util.spec_from_file_location('km_doc_ids', HERE / 'doc_ids.py')
doc_ids = importlib.util.module_from_spec(_doc_spec)
_doc_spec.loader.exec_module(doc_ids)
ROOT = HERE.parents[1]
REPOS = ('app', 'corelib', 'builder')
DEFAULT = ROOT.parent / 'KanaMemory-Local' / 'projects' / 'KanaMemory' / 'board'
KINDS = {'goal','research','version','asset','gap'}
STATES = {'gap','deferred','unknown'}
TEMPLATE = HERE / 'board.html'
def require(ok, message):
    if not ok: raise ValueError(message)

def unique(pairs):
    require(len(dict(pairs)) == len(pairs), 'JSON 有重复字段')
    return dict(pairs)

def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',',':'),allow_nan=False)

def digest(o):
    return hashlib.sha256(encode(o).encode()).hexdigest()

def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')

def git(repo, *args):
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL='file',
               GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0')
    return subprocess.check_output(['git','-C',str(repo),'-c','core.fsmonitor=false',*args],
                                   env=env,timeout=25).decode('utf8').strip()

def source(repo, name):
    f = repo / name
    require(f.resolve()==f and f.is_file() and f.stat().st_nlink == 1, '来源不安全 '+name)
    text=f.read_text('utf-8-sig')
    require(text.strip()==git(repo,'show','HEAD:'+name).replace('\r\n','\n').lstrip('\ufeff'),'输入与提交不符 '+name)
    return text

def validate(items):
    by_key={}
    for row in items:
        fields=set('project id kind revision title owner spec criteria depends state detail'.split())
        extra={'acceptance','refs','aliases','parent','scope'}
        require(isinstance(row,dict) and set(row) in (fields,fields|extra),'声明字段不匹配')
        name=row['project']
        require(name in REPOS and re.fullmatch(r'[\w.-]{1,72}',row['id']),'仓或原号无效')
        k=name+'/'+row['id']
        require(k not in by_key,'重复键 '+k)
        require(type(row['revision']) is int and row['revision']>0,'修订无效 '+k)
        require(row['kind'] in KINDS and row['state'] in STATES,'只允许未验文档基线 '+k)
        require(all(isinstance(row[f],str) and row[f].strip() for f in ('title','detail','owner','spec')),'缺字段 '+k)
        ref=row['spec']
        require(doc_ids.valid(ref) or re.fullmatch(r'docs/[^\\:#?]+\.md',ref) and '..' not in PurePosixPath(ref).parts,'文档路径无效 '+k)
        if 'scope' in row:
            require(row['scope'] in ('unknown','gap','hold','deferred','recorded','superseded') and
                    row['acceptance'] and row['refs'] and type(row['parent'])==str,'无效文档登记 '+k)
            require(all(doc_ids.valid(q) or re.fullmatch(r'(?:(?:app|builder|corelib)/)?(?:docs/[^\\:#?]+\.(?:md|csv)|BOARD\.md|README\.md):[1-9]\d*(?:-[1-9]\d*)?',q)
                        and '..' not in PurePosixPath(q).parts for q in row['refs']),'来源行无效 '+k)
        for f in ('criteria','depends')+ (('acceptance','refs','aliases') if 'scope' in row else ()):
            v=row[f]
            require(isinstance(v,list) and all(type(z)==str and z.strip() for z in v) and len(set(v))==len(v),'列表无效 '+k)
        require(row['criteria'] and all(re.fullmatch(r'.+@[1-9][0-9]*',q) for q in row['criteria']),'验标无效 '+k)
        by_key[k]=dict(row,key=k,depends=sorted(row['depends']),criteria=sorted(row['criteria']))
    active,done=set(),set()
    def visit(k):
        require(k in by_key,'缺依赖 '+k)
        require(k not in active,'循环依赖 '+k)
        if k in done:return
        active.add(k)
        for x in by_key[k]['depends']:visit(x)
        if by_key[k].get('parent'):visit(by_key[k]['parent'])
        active.remove(k)
        done.add(k)
    for k in by_key:visit(k)
    return dict(sorted(by_key.items()))

AREAS = {'app':('APP','程序'), 'corelib':('LIB','内容'), 'builder':('KIT','联合构建')}

def order_levels(orders):
    """Longest prerequisite path for acceptance. No dispatch or task state."""
    by_key={r['key']:r for r in orders}
    levels={}
    for r in orders:
        key=r['key']
        deps=r['depends']
        require(r['priority'] in ('P0','P1','P2'),'优先级无效 '+key)
        require(type(deps) is list and all(type(q) is str and q in by_key and q!=key for q in deps)
                and len(deps)==len(set(deps)),'缺少前置工单、自引用或重复引用 '+key)
    for r in orders:
        require(all(by_key[q]['priority']<=r['priority'] for q in r['depends']),
                '前置工单优先级过低 '+r['key'])
    while len(levels)<len(by_key):
        before=len(levels)
        for key,r in by_key.items():
            if key not in levels and all(d in levels for d in r['depends']):
                levels[key]=1+max((levels[d] for d in r['depends']),default=0)
        require(before<len(levels),'工单依赖成环')
    return levels

def current_cards(doc, declarations):
    """Build the two active collections. Document declarations are references only."""
    require(type(doc) is dict and set(doc)=={'version','status','orders'} and
            type(doc['version']) is int and doc['version'] in (2,3),'当前看板版本无效')
    cards, titles, seen = {}, set(), set()
    for section,kind,state in [('status','status','current'),('orders','order','open')]:
        rows=doc[section]
        require(type(rows) is list,'需要数组 '+section)
        fields={'project','id','title','revision'}
        fields.update({'facts'} if kind=='status' else {'now','target','first','checks','refs','docs','priority','depends'})
        for r in rows:
            require(type(r) is dict and set(r)==fields,'只接受现状或目标工单规定的字段')
            name=r['project']
            require(type(name) is str and name in AREAS,'归属无效')
            prefix,owner=AREAS[name]
            ident=r['id']
            require(type(ident) is str and type(r['revision']) is int and r['revision']>0,'编号或修订无效')
            if kind=='status':
                require(ident=='NOW-'+prefix and name not in seen,'现状编号错误或重复')
                seen.add(name)
                strings,lines=[r['title']],r['facts']
            else:
                require(re.fullmatch(prefix+r'-[0-9]{2,5}',ident),'工单编号错误 '+ident)
                strings,lines=[r[k] for k in ('title','now','target','first')],r['checks']
                require(type(r['refs']) is list and all(type(x) is str and x in declarations for x in r['refs'])
                        and len(set(r['refs']))==len(r['refs']),'文档来源不符 '+ident)
                docs=r['docs']
                def doc_ok(x):
                    if doc['version']==3:
                        return doc_ids.valid(x)
                    return (type(x) is str and re.fullmatch(
                        r'(?:app|corelib|builder)/docs/(?:[^/\\:#?]+/)*[^/\\:#?]+\.md:[1-9]\d*(?:-[1-9]\d*)?',x)
                        and '..' not in x.split('/') and '.' not in x.split('/'))
                require(type(docs) is list and docs and all(map(doc_ok,docs))
                        and len(set(docs))==len(docs),'工单设计依据无效 '+ident)
            require(type(lines) is list and lines and
                    all(type(t) is str and t==t.strip() and t and '\n' not in t for t in strings+lines)
                    and len(set(strings+lines))==len(strings+lines),'需写清具体事实、行动和验收 '+ident)
            key=name+'/'+ident
            require(key not in declarations and key not in cards and r['title'] not in titles,'编号或标题重复 '+key)
            titles.add(r['title'])
            cards[key]=dict(r,key=key,kind=kind,state=state,owner=owner)
    require(seen==set(AREAS),'三个领域各需一份现状')
    order_levels([r for r in cards.values() if r['kind']=='order'])
    return dict(sorted(cards.items()))

def documents(repos, tables, working=False):
    for name, r in repos.items():
        if working:
            paths=(p.relative_to(r).as_posix() for p in [*r.glob('*.md'),*r.glob('docs/**/*.md'),*r.glob('docs/**/*.csv')])
        else:
            paths=git(r,'ls-tree','-r','-z','--name-only','HEAD').split('\0')
        for path in sorted(paths):
            if not (path.lower().endswith('.md') or
                    (tables[name] and path.lower().endswith('.csv') and path.startswith('docs/'))):
                continue
            yield name,path,(working_file if working else source)(r,path)


def working_file(r,path):
    f=r/path
    require(f.resolve()==f and f.is_file() and f.stat().st_nlink==1,'来源不安全 '+path)
    return f.read_text('utf-8-sig')


def document_sources(repos,working=False):
    read=working_file if working else source
    rows=[]
    tables={}
    for name,r in repos.items():
        doc=json.loads(read(r,'km-project.json'),object_pairs_hook=unique)
        tables[name]=doc.pop('tables',{})
        require(set(doc)=={'schema_version','project','items'} and doc['schema_version']==2
                and doc['project']==name and doc['items'] and isinstance(tables[name],dict),'声明版本或仓名不符')
        for row in doc['items']:
            require('project' not in row,'非法仓名覆盖')
            rows.append(dict(row,project=name))
    declarations=validate(rows)
    active=json.loads(read(repos['builder'],'config/current-board.json'),object_pairs_hook=unique)
    require(active['version']==3,'当前看板须使用稳定文档编号')
    cards=current_cards(active,declarations)
    index=doc_ids.resolve(rows,cards,documents(repos,tables,working),tables)
    return cards,index


def sources():
    repos={n:ROOT/n for n in REPOS}
    common=set()
    for r in repos.values():
        g=r/'.git'
        require(r.resolve()==r and g.resolve()==g and (g.is_dir() or g.is_file())
                and Path(git(r,'rev-parse','--show-toplevel'))==r,'需要同级独立的 Git 工作区')
        gitdir=Path(git(r,'rev-parse','--path-format=absolute','--git-common-dir'))
        require(gitdir.resolve()==gitdir and gitdir.is_dir() and gitdir not in common,'仓库身份重合')
        common.add(gitdir)
    def heads():
        for r in repos.values():
            require(not git(r,'status','--porcelain','--untracked-files=all'),'请先核对未提交变更 '+r.name)
        return {n:git(r,'rev-parse','HEAD') for n,r in repos.items()}
    pins=heads()
    lock=json.loads(source(repos['builder'],'west.yml'),object_pairs_hook=unique)['manifest']
    require(lock['self']=={'path':'builder'} and len(lock['projects'])==2 and
            {p['name'] for p in lock['projects']}=={'app','corelib'},'清单范围不符')
    for p in lock['projects']:
        name=p['name']
        require(p['path']==name and pins[name]==p['revision'],'未锁定的工作区 '+name)
    cards,locations=document_sources(repos)
    require(heads()==pins,'读取期间提交变化')
    return pins,cards,locations

def safe_folder(folder):
    raw=folder.absolute()
    path=raw.resolve()
    require(path==raw and path!=ROOT and ROOT not in path.parents and path not in ROOT.parents,'运行区必须独立，不能重定向')
    require(path.name=='board' and 'KanaMemory-Build' not in path.parts,'实例目录必须以 board 结尾并独立于构建区')
    return path

def checked(path):
    require(path.resolve()==path and not path.is_symlink() and not path.is_junction(),'拒绝重定向 '+path.name)
    if path.exists():require(path.is_file() and path.stat().st_nlink==1,'拒绝复用非独占文件 '+path.name)
    return path

@contextmanager
def database(folder,mode='ro'):
    folder=safe_folder(folder)
    db=checked(folder/'baseline.sqlite3')
    for tail in ('-journal','-shm','-wal'):checked(db.with_name(db.name+tail))
    if mode=='new':
        folder.mkdir(parents=True,exist_ok=True)
        require(not any(folder.iterdir()),'实例非空，不能覆盖。请先使用 diff')
        db.open('xb').close()
    with closing(sqlite3.connect(db.as_uri()+'?mode='+('ro' if mode=='ro' else 'rw'),uri=True,timeout=5)) as c:
        c.execute('PRAGMA temp_store=MEMORY')
        if mode=='ro':c.execute('PRAGMA query_only=ON')
        c.execute('BEGIN' if mode=='ro' else 'BEGIN IMMEDIATE')
        if mode=='new':
            c.execute('CREATE TABLE control (id INTEGER PRIMARY KEY CHECK(id=1), schema_version INTEGER CHECK(schema_version=1), paused INTEGER NOT NULL CHECK(paused=1), dispatch INTEGER NOT NULL CHECK(dispatch=0), pins TEXT, digest TEXT, at TEXT)')
            c.execute('CREATE TABLE cards (key TEXT PRIMARY KEY, body TEXT NOT NULL, orphan INTEGER NOT NULL CHECK(orphan IN (0,1)))')
            c.execute('CREATE TABLE notes (id INTEGER PRIMARY KEY, key TEXT, revision INTEGER, note TEXT, at TEXT, UNIQUE(key,revision,note))')
        else:
            require(c.execute('SELECT id,schema_version,paused,dispatch FROM control').fetchall()==[(1,1,1,0)],'实例策略不符')
        yield c
        if mode!='ro':c.commit()

def catalog(c):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='register_meta'").fetchone():
        return {}
    meta,stamp=c.execute('SELECT meta,stamp FROM register_meta WHERE id=1').fetchone()
    data=dict(meta=json.loads(meta),rows=[])
    for pos,key,body in c.execute('SELECT pos,key,body FROM register_rows ORDER BY pos'):
        row=json.loads(body)
        require(pos==len(data['rows']) and key==row['key'],'查阅索引主键或顺序不符')
        data['rows'].append(row)
    require(digest(data)==stamp,'查阅索引摘要不符')
    return data

def read_catalog(path,items):
    doc=json.loads(checked(path.resolve()).read_text('utf8'),object_pairs_hook=unique)
    return validate_catalog(doc,items)

def validate_catalog(doc,items):
    require(set(doc)=={'meta','rows'} and doc['meta']['base']==digest(items) and doc['meta']['read_only'] is True,'登记依据与基线不符')
    require(not set(doc['meta'])-{'base','read_only','files','counts','coverage','merges'},'不允许额外控制字段')
    known=set(items)
    for row in doc['rows']:
        require(isinstance(row,dict) and not set(row)-set('key id group state title detail refs links acceptance owner project origin aliases'.split()),'登记字段超出查阅范围')
        key=row['key']
        require(key.startswith(('old/','ref/','file/')) and key not in known and row['title'] and row['refs'],'重复或无来源 '+key)
        require(row['state'] in ('gap','unknown','hold','deferred','recorded','superseded','history','reference'),'只能登记只读索引')
        known.add(key)
    require(all(k in known for r in doc['rows'] for k in r.get('links',[])),'跨表关联失联')
    return doc

def fetch(c):
    pins,sig,at=c.execute('SELECT pins,digest,at FROM control').fetchone()
    cards=[dict(json.loads(b),orphan=bool(o)) for b,o in c.execute('SELECT body,orphan FROM cards ORDER BY key')]
    active={d['key']:{k:v for k,v in d.items() if k!='orphan'} for d in cards if not d['orphan']}
    require(digest(active)==sig,'基线摘要不符，停止读取')
    notes=[dict(zip(('key','revision','note','at'),r)) for r in c.execute('SELECT key,revision,note,at FROM notes ORDER BY id')]
    reg=catalog(c)
    locations={}
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_index'").fetchone():
        body,stamp=c.execute('SELECT body,stamp FROM document_index WHERE id=1').fetchone()
        locations=json.loads(body,object_pairs_hook=unique)
        require(digest([json.loads(pins),locations])==stamp,'文档定位摘要不符')
    return dict(locations=locations,pins=json.loads(pins),digest=sig,at=at,cards=cards,notes=notes,paused=True,dispatch=False,live=False,
                register=reg,register_hash=digest(reg) if reg else None,stale=bool(reg and reg['meta']['base']!=sig))

def plan(c,pins,items,mode,expected=None,register=None,locations=None):
    old={} if mode=='init' else fetch(c)
    active=any(r.get('kind') in ('status','order') for r in items.values())
    if active or any(r.get('kind') in ('status','order') for r in old.get('cards',[])):
        require(active and not old.get('register') and register is None and
                all(r.get('kind') in ('status','order') for r in [*items.values(),*old.get('cards',[])]),
                '新看板仅接受现状和目标工单，旧库单独保全')
    if register is not None:validate_catalog(register,items)
    old_reg=old.get('register_hash')
    new_reg=digest(register) if register is not None else old_reg
    previous=old.get('locations',{})
    if locations is None:
        locations=previous
    token=digest([old.get('pins'),old.get('digest'),pins,items,old_reg,new_reg,previous,locations])
    relocated=[]
    existing={r['key']:r for r in old.get('cards',[])}
    changes=[]
    conflicts=[]
    for key,r in items.items():
        prev=existing.get(key)
        if prev:
            before={k:v for k,v in prev.items() if k!='orphan'}
            if r==before and not prev['orphan']:continue
            # Only the document pointers are replaceable without a business revision.
            # Declaration IDs, checks, target, scope, dependencies etc. still conflict.
            if (r.get('kind')=='order' and not prev['orphan'] and
                    dict(before,docs=r['docs'])==r and all(map(doc_ids.valid,r['docs']))):
                relocated.append(key)
                continue
            if r['revision']<prev['revision'] or (r['revision']==prev['revision'] and
                    (active or any(r.get(k)!=prev.get(k) for k in ('criteria','depends','kind','state','detail','parent','scope','acceptance')))):
                conflicts.append(key)
        changes.append(key)
    removed=[k for k,v in existing.items() if k not in items and not v['orphan']]
    result=dict(expected=token,changed=changes,orphaned=removed,conflict=conflicts,pins_changed=pins!=old.get('pins'))
    if relocated or locations!=previous:
        result.update(relocated=relocated,locations_changed=locations!=previous)
    if old_reg or new_reg:result.update(register_changed=old_reg!=new_reg,register_hash=new_reg)
    if mode=='diff':return result
    require(mode=='init' or mode=='sync' and expected==token,'预览已过期或未指定 --expect')
    require(not conflicts,'同版冲突或修订倒退，保留旧值')
    if new_reg!=old_reg:
        require(mode=='sync' and register and digest(items)==register['meta']['base'],'仅可在明确核对后更新本地查阅索引')
        c.execute('CREATE TABLE IF NOT EXISTS register_meta(id INTEGER PRIMARY KEY CHECK(id=1),meta TEXT NOT NULL,stamp TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS register_rows(pos INTEGER PRIMARY KEY,key TEXT UNIQUE NOT NULL,body TEXT NOT NULL)')
        c.execute('DELETE FROM register_rows')
        c.executemany('INSERT INTO register_rows VALUES(?,?,?)',((i,r['key'],encode(r)) for i,r in enumerate(register['rows'])))
        c.execute('INSERT OR REPLACE INTO register_meta VALUES(1,?,?)',(encode(register['meta']),new_reg))
    elif not changes and not removed and not relocated and locations==previous and not result['pins_changed']:return result
    if locations or previous:
        c.execute('CREATE TABLE IF NOT EXISTS document_index(id INTEGER PRIMARY KEY CHECK(id=1),body TEXT NOT NULL,stamp TEXT NOT NULL)')
        c.execute('INSERT OR REPLACE INTO document_index VALUES(1,?,?)',(encode(locations),digest([pins,locations])))
    for key in changes+relocated:
        c.execute('INSERT OR REPLACE INTO cards VALUES(?,?,0)',(key,encode(items[key])))
    for key in removed:c.execute('UPDATE cards SET orphan=1 WHERE key=?',(key,))
    c.execute('INSERT OR REPLACE INTO control VALUES(1,1,1,0,?,?,?)',(encode(pins),digest(items),now()))
    return result

def note(c,key,revision,text):
    text=text.strip()
    require(0<len(text)<=500,'备注需要 1–500 字')
    require(any(r['key']==key and not r['orphan'] and r['revision']==revision for r in fetch(c)['cards']),'未知、失联或过期的目标')
    c.execute('INSERT OR IGNORE INTO notes(key,revision,note,at) VALUES(?,?,?,?)',(key,revision,text,now()))

def view(folder):
    with database(folder) as c:return fetch(c)

def visible(snapshot):
    if not any(r['kind'] in ('status','order') for r in snapshot['cards']):return snapshot
    active=[r for r in snapshot['cards'] if not r['orphan']]
    orders=[r for r in active if r['kind']=='order']
    if orders and any('priority' in r for r in orders):
        levels=order_levels(orders)
        active=[r for r in active if r['kind']=='status']+[
            dict(r,level=levels[r['key']]) for r in sorted(orders,
                key=lambda r:(r['priority'],levels[r['key']],REPOS.index(r['project']),r['id']))]
    revisions={(r['key'],r['revision']) for r in active}
    return dict(snapshot,cards=active,notes=[n for n in snapshot['notes'] if (n['key'],n['revision']) in revisions])

def render(snapshot,online=False):
    snapshot=visible(snapshot)
    content=dict(snapshot,online=online,cards=[dict(c) for c in snapshot['cards']])
    if not online and any(r.get('spec') for r in content['cards']):
        content['docs']={n:(ROOT/n/'docs'/'README.md').as_uri() for n in REPOS}
        for r in content['cards']:
            if not r['orphan'] and r.get('spec'):r['url']=(ROOT/r['project']/r['spec']).as_uri()
    return TEMPLATE.read_text('utf8').replace('@@BOARD@@',encode(content).replace('<',r'\u003c')).encode('utf8')

def export(folder):
    data=view(folder)
    path=checked(folder/'index.html')
    with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
        tmp=Path(f.name)
        f.write(render(data))
    tmp.replace(path)
    return path

def serve(folder):
    # Each launch has its own local session. Nothing persists in a URL or log.
    key=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def reply(self,status,body=b'',mime='text/plain'):
            self.send_response(status)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            if self.path!='/' or self.headers.get('Host')!=host:return self.reply(404)
            self.reply(200,render(dict(cards=[],notes=[],pins={}),True),'text/html')
        def do_POST(self):
            try:
                n=int(self.headers.get('Content-Length','0'))
                require(0<n<=4096 and not self.headers.get('Transfer-Encoding'),'bad length')
                raw=self.rfile.read(n)
                if self.headers.get('Host')!=host or self.headers.get('Origin')!=origin or not hmac.compare_digest(
                        self.headers.get('Authorization','').encode(),('Bearer '+key).encode()):
                    return self.reply(403)
                require(self.headers.get('Content-Type')=='application/json','bad type')
                payload=json.loads(raw,object_pairs_hook=unique)
                if self.path=='/note' and type(payload)==dict and set(payload)=={'key','revision','text'}:
                    require(type(payload['revision'])==int and type(payload['key'])==str and type(payload['text'])==str,'bad fields')
                    with database(folder,'rw') as c:note(c,**payload)
                    export(folder)
                elif self.path!='/view' or payload!={}:return self.reply(404)
                self.reply(200,encode(visible(view(folder))).encode(),'application/json')
            except (sqlite3.Error,OSError,TypeError,ValueError,AttributeError):self.reply(409)
    class Local(HTTPServer):
        def get_request(self):
            sock,addr=super().get_request()
            sock.settimeout(5)
            return sock,addr
    with Local(('127.0.0.1',0),Handler) as http:
        host='127.0.0.1:'+str(http.server_port)
        origin='http://'+host
        print('本地批注模式，关闭此窗口即停。',flush=True)
        require(webbrowser.open(origin+'/#'+key),'无法打开本机浏览器')
        try:http.serve_forever()
        except KeyboardInterrupt:pass

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('op',choices=['check-docs','init','diff','sync','status','export','open','serve','note'])
    parser.add_argument('--folder',type=Path,default=DEFAULT)
    parser.add_argument('--expect')
    parser.add_argument('--key')
    parser.add_argument('--revision',type=int)
    parser.add_argument('--text',default='')
    opt=parser.parse_args()
    if opt.op=='check-docs':
        cards,index=document_sources({n:ROOT/n for n in REPOS},working=True)
        if opt.key:
            require(opt.key in index,'未引用或不存在的编号 '+opt.key)
        print(encode(dict(scope='working-tree',orders=sum(r['kind']=='order' for r in cards.values()),
                          locations={opt.key:index[opt.key]} if opt.key else len(index))))
        return
    folder=safe_folder(opt.folder)
    # The original management snapshot is kept for provenance only.
    if folder == DEFAULT.resolve() and opt.op not in ('status','diff'):
        raise ValueError('原实例仅保全。请用 Open-Board.cmd 进入 Paperclip，详见 BOARD.md。')
    if opt.op in ('init','diff','sync'):
        pins,items,locations=sources()
        with database(folder,{'init':'new','diff':'ro','sync':'rw'}[opt.op]) as c:
            result=plan(c,pins,items,opt.op,opt.expect,locations=locations)
        print(encode(result))
        if opt.op=='diff':return
    if opt.op=='note':
        with database(folder,'rw') as c:note(c,opt.key,opt.revision,opt.text)
    if opt.op=='status':
        d=visible(view(folder))
        print(encode(dict(digest=d['digest'],count=len(d['cards']),current=sum(r['kind']=='status' for r in d['cards']),
                          orders=sum(r['kind']=='order' for r in d['cards']),pins=d['pins'],paused=True,dispatch=False,live=False,notes=len(d['notes']),
                          register_hash=d['register_hash'],stale=d['stale'],registered=len(d['register'].get('rows',[])))))
        return
    page=export(folder)
    print(page)
    if opt.op=='open':webbrowser.open(page.as_uri())
    if opt.op=='serve':serve(folder)

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,subprocess.SubprocessError) as e:
        print('未完成，请核对实例和三仓输入。',e,file=sys.stderr)
        sys.exit(1)
