"""Provision parked roles in the stopped KanaMemory company. Never invoke a role."""
import sys, pathlib, shutil
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from manage import api, CONTROL, check, read, require, ROOT, HOME
from seed import stopped, exclusive, writeonce

# role, parent, repository skill, base responsibility
ROLES={
 '总协调':('ceo',None,'builder','核对原号与净差异，分清目标、证据和本人决定，协调跨仓依赖。'),
 '程序负责人':('engineer','总协调','app','应用与调度。统筹独立作者、测试及程序专属设备窗口。'),
 '内容负责人':('general','总协调','corelib','教学、改写、权属和许可。按批分开作者与独立校验。'),
 '联合构建负责人':('engineer','总协调','builder','三仓组合、构建和同版证据。签名、发布及本人验收须另核权限。'),
 '工作流恢复':('general','总协调','builder','仅核异常和原件，先联系总协调。不得代替业务岗，不盲目重发。'),
 '日文环境维护':('general','内容负责人','corelib','双语维护。按同一事件接收日文暂停报告，独立核证后再评估恢复。'),
 '独验甲':('qa','总协调',None,'仅经隔离预检审当版候选，不读工单历史或旧评，不兼任作者。'),
 '独验乙':('qa','总协调',None,'与原审互斥。须新身份新线程，不能继承前席判断。')
}

def local_projects(c,receipt,verify):
    mapping={}
    projects=read(CONTROL/'register.json')['projects']
    for repo,owner in [('app','程序负责人'),('corelib','内容负责人'),('builder','联合构建负责人')]:
        local=ROOT/repo
        require(local.resolve()==local and (local/'.git').is_dir() and (local/'.git').resolve()==local/'.git','unexpected workspace '+repo)
        path='/projects/'+projects[repo]
        project=api(path)
        lead=receipt[owner]['id']
        require(project['companyId']==c.split('/')[-1] and project['status']=='backlog','project activity')
        if not project.get('leadAgentId') and not verify:
            stopped(c)
            api(path,{'leadAgentId':lead},'PATCH')
        require(api(path).get('leadAgentId')==lead,'project lead '+repo)
        rows=api(path+'/workspaces')
        if not rows and not verify:
            stopped(c)
            api(path+'/workspaces',dict(name=repo,cwd=str(local),sourceType='local_path',isPrimary=True))
            rows=api(path+'/workspaces')
        import workspaces
        rec=workspaces.config(repo)
        if rec:
            workspaces.check_rows(rec,rows)
            mapping[repo]=dict(workspaceId=rec['ids']['original'],lead=lead)
            print(repo,owner,'linked worktrees, no hooks')
            continue
        require(len(rows)==1,'workspace ambiguity '+repo)
        ws=rows[0]
        require(ws['projectId']==projects[repo] and ws['sourceType']=='local_path' and ws['isPrimary'] and
                pathlib.Path(ws['cwd'])==local and not any(ws.get(k) for k in
                ('repoUrl','setupCommand','cleanupCommand','remoteWorkspaceRef')),'workspace mismatch '+repo)
        mapping[repo]=dict(workspaceId=ws['id'],lead=lead)
        print(repo,owner,'local, no hooks')
    if verify: require(read(CONTROL/'projects.json')==mapping,'workspace links')
    else: writeonce(CONTROL/'projects.json',mapping)

def park(verify=False):
    check()
    co=read(CONTROL/'company.json')
    c='/companies/'+co['id']
    stopped(c)
    skills=read(CONTROL/'skills.json')
    agents=api(c+'/agents')
    known={a['name']:a for a in agents}
    require(len(known)==len(agents) and set(known)<=set(ROLES),'unexpected roster')
    receipt={}
    for name,(role,boss,repo,scope) in ROLES.items():
        lead=receipt[boss]['id'] if boss else None
        adapter='codex_local' if repo else 'process'
        skill=skills[repo]['key'] if repo else None
        if name not in known:
            require(not verify and not api(c)['requireBoardApprovalForNewAgents'],'approval required')
            stopped(c)
            opts=dict(name=name,role=role,reportsTo=lead,capabilities=scope,adapterType=adapter,runner='legacy',
              permissions=dict(canCreateAgents=False,canCreateSkills=False),
              runtimeConfig={'heartbeat':{'enabled':False,'intervalSec':0,'wakeOnDemand':False,'maxConcurrentRuns':1}},
              desiredSkills=[skill] if skill else [])
            if repo:
                opts.update(adapterConfig=dict(engine='cli',cwd=str(ROOT/repo),command='codex',search=False,
                  dangerouslyBypassApprovalsAndSandbox=False,extraArgs=['--sandbox','read-only']),
                  instructionsBundle={'entryFile':'AGENTS.md','files':{'AGENTS.md':(
                    '# KanaMemory · '+name+'\n\n'+scope+'\n\n'
                    '先查公司停令、原号、修订、本人权限及验标。有停令或无法核实即停。三仓协作唯一入口为 Paperclip。'
                    '规则见同级 builder/BOARD.md 与技能 '+skills[repo]['name']+'。具体工作优先交给职责分离的子代理。'
                    '不得从备注推定授权，不直接唤醒旧流程，不接入 Gemini，不向独验席提供历史。\n')}})
            else:
                opts['adapterConfig']=dict(command=sys.executable,cwd=str(HOME/'control'),
                    args=['-I','-B','-S','-X','utf8',str(ROOT/'builder/tools/paperclip/blind_review.py')],timeoutSec=270)
            result=api(c+'/agents',opts)
            a=result.get('agent',result)
        else:a=known[name]
        path='/agents/'+a['id']
        require(a['companyId']==co['id'] and a['adapterType']==adapter and a.get('reportsTo')==lead and a['role']==role,'unexpected identity '+name)
        if a['status']!='paused':
            require(not verify and a['status'] in ('idle','error') and not a.get('lastHeartbeatAt'),'unexpected activity '+name)
            api(path+'/pause',{})
        a=api(path)
        hb=a['runtimeConfig']['heartbeat']
        require(a['status']=='paused' and not a.get('lastHeartbeatAt') and hb['enabled'] is False and hb['wakeOnDemand'] is False,name+' not parked')
        if not verify and (a['permissions'].get('canCreateAgents') or a['permissions'].get('canCreateSkills') or a['permissions'].get('canAssignTasks',True)):
            api(path+'/permissions',dict(canCreateAgents=False,canCreateSkills=False,canAssignTasks=False),'PATCH')
            a=api(path)
        print(name,'limits',[(k,a['permissions'].get(k)) for k in ['canCreateAgents','canCreateSkills','canAssignTasks']],a.get('canAssignTasks'))
        require(not a['permissions'].get('canCreateAgents') and not a['permissions'].get('canCreateSkills') and a['permissions'].get('canAssignTasks') is False,name+' permissions')
        if repo:
            require(a['adapterConfig'].get('dangerouslyBypassApprovalsAndSandbox') is False,name+' sandbox')
            ss=api(path+'/skills')
            require(skill in ss['desiredSkills'],name+' skill missing')
        print(name,adapter,a['status'],flush=True)
        receipt[name]=dict(id=a['id'],adapter=adapter,parent=lead,skill=skill)
    stopped(c)
    if verify:require(read(CONTROL/'team.json')==receipt,'roster changed')
    else:writeonce(CONTROL/'team.json',receipt)
    local_projects(c,receipt,verify)
    stopped(c)

if __name__=='__main__':
    require(sys.argv[1:] in [['park'],['verify'],['link']],'expected park, link or verify')
    with exclusive():
        if sys.argv[1]=='link':
            check()
            c='/companies/'+read(CONTROL/'company.json')['id']
            stopped(c)
            local_projects(c,read(CONTROL/'team.json'),False)
            stopped(c)
        else: park(sys.argv[1]=='verify')
