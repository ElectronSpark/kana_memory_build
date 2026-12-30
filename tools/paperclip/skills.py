"""Create missing local company skills only. Reject edits or conflicting versions."""
import sys,pathlib,hashlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from manage import api, read, CONTROL, require, check, ROOT
from seed import stopped, exclusive, writeonce
NAMES={'builder':'kanamemory-paperclip','app':'kanamemory-program','corelib':'kanamemory-content'}

def register(root,verify=False):
    check()
    company=read(CONTROL/'company.json')
    c='/companies/'+company['id']
    stopped(c)
    print('agent approval required',api(c)['requireBoardApprovalForNewAgents'])
    print('agents',len(api(c+'/agents')))
    records={}
    for repo,name in NAMES.items():
        doc=(root/repo/'.agents/skills'/name/'SKILL.md').read_text(encoding='utf-8')
        require(doc.startswith('---\nname: '+name+'\ndescription: '),'skill name')
        rows=api(c+'/skills')
        if isinstance(rows,dict):rows=rows['skills']
        found=[x for x in rows if x['slug']==name or x['name']==name]
        if not found:
            require(not verify,'missing '+name)
            x=api(c+'/skills',dict(name=name,slug=name,markdown=doc,sharingScope='company',idempotencyKey='km.skills.'+name))
        else:
            require(len(found)==1,'ambiguous '+name)
            x=found[0]
        record=api(c+'/skills/'+x['id']+'/files?path=SKILL.md')
        require(record['content'].replace('\r\n','\n')==doc and x['sharingScope']=='company','skill source conflict '+name)
        records[repo]=dict(name=name,id=x['id'],key=x['key'],version=x['currentVersionId'],sha256=hashlib.sha256(doc.encode()).hexdigest())
        print(name,'matched',x['key'])
    stopped(c)
    if verify:require(read(CONTROL/'skills.json')==records,'skill register')
    else: writeonce(CONTROL/'skills.json',records)

if __name__=='__main__':
    require(sys.argv[1:] in [['add'],['verify']],'expected add or verify')
    with exclusive():register(ROOT,sys.argv[1]=='verify')
