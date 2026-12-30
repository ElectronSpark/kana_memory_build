"""One-time, additive Paperclip baseline import. Never synchronizes live state back to Git."""
import sys, pathlib, json, collections, argparse, msvcrt, contextlib

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from manage import api, check, HOME, ROOT, CONTROL, read, require
import board

def sources(cutover):
    if not cutover:
        pins, cards, _ = board.sources()
        return pins,cards,'git'
    # Retain original field values. Only document locations may change on the way to v3.
    old=board.view(board.DEFAULT)
    require(old['paused'] and not old['dispatch'] and not old['notes'], 'Inspect original notes and state')
    repos={k:ROOT/k for k in board.REPOS}
    pins={k:board.git(r,'rev-parse','HEAD') for k,r in repos.items()}
    require(pins==old['pins'],'old board pins changed')
    cards,_=board.document_sources(repos,working=True)
    oldcards={c['key']:{k:v for k,v in c.items() if k!='orphan'} for c in old['cards'] if not c['orphan']}
    require(set(oldcards)==set(cards),'scope changed')
    for k,o in oldcards.items():
        require({a:b for a,b in o.items() if a!='docs'}=={a:b for a,b in cards[k].items() if a!='docs'}, 'changed '+k)
    return pins,cards,'sqlite:'+old['digest']+' + working-tree-doc-ids'

def writeonce(file,data):
    if file.exists():
        require(read(file)==data, 'existing snapshot differs '+file.name)
    else:
        with file.open('x',encoding='utf8') as out:
            json.dump(data,out,ensure_ascii=False,indent=2)

def new_company():
    meta=CONTROL/'company.json'
    allc=api('/companies')
    require(len(allc)<=1,'instance not dedicated')
    if meta.exists():
        company=read(meta)
        require(allc and allc[0]['id']==company['id'] and allc[0]['name']=='KanaMemory','wrong company')
    else:
        require(not allc,'company exists without binding')
        x=api('/companies',dict(name='KanaMemory',description='日语学习应用 · 三仓协作。当前仅管理，所有业务暂停。', aiBillingPolicy='subscription_only'))
        company={k:x[k] for k in ['id','issuePrefix']}
        writeonce(meta,company)
        api('/companies/'+x['id']+'/emergency-stop',{'reason':'按用户决定暂停全部业务。只允许管理与基线迁入。'})
    return company

def stopped(c):
    s=api(c+'/stop-status')
    require(s['emergencyStopped'] and s['verifiedStopped'] and s['admissionBlocked'],'stop required')
    return s

def allissues(c):
    out=[]
    while True:
        page=api(c+f'/issues?limit=100&offset={len(out)}')
        if not page: return out
        require(isinstance(page,list) and not {x['id'] for x in out}.intersection(x['id'] for x in page),'pagination mismatch')
        out+=page

NAMES={'app':'应用 · app','corelib':'教材与核心库 · corelib','builder':'联合构建 · builder'}
PRIO={'P0':'critical','P1':'high','P2':'medium'}
COLORS={'P0':'#dc2626','P1':'#d97706','P2':'#2563eb'}
def project(t):
    return dict(name=NAMES[t['project']],status='backlog',description=(
        f"## {t['title']}\n\n"+'\n'.join('- '+q for q in t['facts'])+
        f"\n\n基线原号 \x60{t['key']}\x60 · r{t['revision']} · {t['owner']}\n\n"
        "工单按原号检索。前置限制最终验收，允许独立准备。协作以 Paperclip 为准，设计依据见 builder/BOARD.md。"))

def description(t,back,links,company):
    def refs(values):
        return '、'.join('\x60'+x+'\x60' for x in values) or '无'
    def related(values):
        return '、'.join(f"[{k}](/{company}/issues/{links[k]})" if links else k for k in values) or '无'
    return (f"原号 \x60{t['key']}\x60 · r{t['revision']} · {t['owner']} · {t['priority']}\n\n"
      f"## 现状\n\n{t['now']}\n\n## 目标\n\n{t['target']}\n\n## 可先做\n\n{t['first']}\n\n"
      "## 验收条件\n\n"+'\n'.join('- [ ] '+s for s in t['checks'])+
      f"\n\n## 验收关系\n\n前置（仅限最终验收）　{related(t['depends'])}\n\n后续　{related(sorted(back[t['key']]))}\n\n"
      f"## 依据\n\n原始声明　{refs(t['refs'])}\n\n永久编号　{refs(t['docs'])}")

def matching(row,values):
    return all(row.get(k)==v for k,v in values.items())

def seed(pins,cards,origin,verify=False):
    check()
    if verify: company=read(CONTROL/'company.json')
    else: company=new_company()
    c='/companies/'+company['id']
    stopped(c)
    snap=dict(pins=pins,source=origin,cards=cards)
    if verify or (CONTROL/'register.json').exists():
        require(read(CONTROL/'baseline.json')==snap,'snapshot changed')
        verify=True  # Once sealed, even seed mode only verifies. Never recreate moved or deleted work.
    else: writeonce(CONTROL/'baseline.json',snap)
    print('binding',company,flush=True)
    def create(path,data):
        require(not verify,'missing '+path)
        return api(c+path,data)
    oldprojects=api(c+'/projects')
    projects={}
    require(all(p['name'] in NAMES.values() for p in oldprojects),'unexpected project')
    for t in cards.values():
        if t['kind']!='status':continue
        req=project(t)
        rows=[p for p in oldprojects if p['name']==req['name']]
        if not rows:rows=[create('/projects',dict(**req,idempotencyKey='km.project.'+t['key']))]
        require(len(rows)==1 and matching(rows[0],req),'project differs '+t['key'])
        projects[t['project']]=rows[0]['id']
    labels={p['name']:p['id'] for p in api(c+'/labels')}
    for name,color in COLORS.items():
        if name not in labels:labels[name]=create('/labels',dict(name=name,color=color))['id']
    orders=[x for x in cards.values() if x['kind']=='order']
    levels=board.order_levels(orders)
    orders.sort(key=lambda x:(x['priority'],levels[x['key']],x['key']))
    back=collections.defaultdict(list)
    for r in orders:
        for k in r['depends']:back[k].append(r['key'])
    known={t['key']:t for t in orders}
    def inventory():
        seen={}
        for x in allissues(c):
            k=x['title'].split(' · ')[0]
            require(k in known and k not in seen,'extra or duplicate '+k)
            seen[k]=x
        return seen
    existing=inventory()
    def payload(t):
        return dict(projectId=projects[t['project']],title=t['key']+' · '+t['title'],status='backlog',
             priority=PRIO[t['priority']],reviewPolicy='not_creator',assigneeAgentId=None,assigneeUserId=None)
    for t in orders:
        k=t['key']
        if k not in existing:
            existing[k]=create('/issues',dict(**payload(t),labelIds=[labels[t['priority']]],
                description=description(t,back,None,company['issuePrefix']),idempotencyKey='km.seed.'+k))
            if len(existing)%25==0:print('registered',len(existing),flush=True)
    links={k:x['identifier'] for k,x in existing.items()}
    require(len(set(links.values()))==len(orders),'duplicate identifiers')
    for i,t in enumerate(orders):
        k=t['key']
        path='/issues/'+existing[k]['id']
        x=api(path)
        require(matching(x,payload(t)), ('mismatch',k,[a for a,b in payload(t).items() if x.get(a)!=b]))
        require(labels[t['priority']] in (x.get('labelIds') or [a['id'] for a in x.get('labels',[])]),'label '+k)
        want=description(t,back,links,company['issuePrefix'])
        if x['description']!=want:
            require(not verify and x['description']==description(t,back,None,company['issuePrefix']) and not x.get('commentCount'),'content changed '+k)
            api(path,{'description':want},'PATCH')
            x=api(path)
        require(x['description']==want and not x.get('blockedByIssueIds') and not x.get('checkoutRunId'),'check '+k)
        if i%40==39: print('read',i+1,flush=True)
    require(set(inventory())==set(known),'not all orders')
    stopped(c)
    result=dict(company=company,pins=pins,source=origin,digest=board.digest(cards),projects=projects,
                priority=dict(collections.Counter(t['priority'] for t in orders)),
                counts=dict(collections.Counter(t['project'] for t in orders)),
                totals={n:sum(len(t[n]) for t in orders) for n in ['docs','checks','refs','depends']},issues=links)
    if verify:require(read(CONTROL/'register.json')==result,'register mismatch')
    else:writeonce(CONTROL/'register.json',result)
    print({k:v for k,v in result.items() if k not in ('issues','pins','projects')})

@contextlib.contextmanager
def exclusive():
    with (CONTROL/'seed.lock').open('a+b') as f:
        f.seek(0)
        msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        try:yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['plan','seed','verify'])
    p.add_argument('--cutover',action='store_true',help='initial local import, SQLite with v3 locators only')
    p.add_argument('--expect')
    args=p.parse_args()
    pins,cards,source=sources(args.cutover)
    expected=board.digest([pins,cards,source])
    if args.mode=='plan':
        print('entries',len(cards),'source',source,'expect',expected)
    else:
        require(args.expect==expected,'preview changed')
        with exclusive():seed(pins,cards,source,args.mode=='verify')
