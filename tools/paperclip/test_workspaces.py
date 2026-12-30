"""Offline linked-tree smoke and fault tests. No running host or production data."""
from pathlib import Path
import hashlib,json,subprocess,sys,tempfile,unittest,uuid
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import workspaces as w

class Trees(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        base=Path(self.tmp).resolve()
        self.root=base/'km'
        self.repo=self.root/'app'
        self.repo.mkdir(parents=True)
        self.dev=base/'trees/development/app'
        self.ctrl=base/'control'
        (self.ctrl/'worktrees-v1').mkdir(parents=True)
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.repo),*args],stderr=subprocess.PIPE).decode().strip()
        git('init','-b','main')
        (self.repo/'.gitignore').write_text('out/\n')
        git('add','.gitignore')
        git('-c','user.name=fixture','-c','user.email=example@invalid','commit','-m','fixture')
        rid=lambda:str(uuid.uuid4())
        self.rec=dict(schema=1,repo='app',base=git('rev-parse','HEAD'),project=rid(),primary='development',ids={k:rid() for k in ['original',*w.AREAS]})
        self.rows=[]
        for area,key in self.rec['ids'].items():
            p=self.repo
            if area!='original':
                p=base/'trees'/area/'app'
                git('worktree','add',*(['--detach'] if area=='review' else ['-b','km/'+area]),str(p),'HEAD')
            self.rows.append(dict(id=key,cwd=str(p),projectId=self.rec['project'],sourceType='local_path',isPrimary=area=='development'))
        (self.ctrl/'register.json').write_text(json.dumps(dict(projects={'app':self.rec['project']})))
        self.file=self.ctrl/'worktrees-v1/app.json'
        self.file.write_text(json.dumps(self.rec))
        self.mock=Mock(return_value=self.rows)
        self.enterContext(patch.multiple(w,ROOT=self.root,BASE=base/'trees',CONTROL=self.ctrl,MAP=self.file.parent,api=self.mock))
        self.j=dict(lane='app',id=rid(),grant=rid(),candidate=hashlib.sha256(b'ok').hexdigest())
    def test_legacy_pin(self):
        self.assertEqual(w.source(self.j),self.repo)
        w.pin(self.j,{})
        self.assertEqual(w.source(self.j),self.dev)
        self.assertRaises(ValueError,w.execution,self.j,{'contextSnapshot':{'paperclipWorkspace':{'cwd':str(self.repo)}}})
        self.file.unlink()
        self.assertRaises(ValueError,w.source,self.j)
        self.file.with_suffix('.active').touch()
        self.assertRaises(ValueError,w.config,'app')
    def test_review(self):
        w.pin(self.j,{})
        root=w.path('app','review')
        self.assertEqual(w.evidence(self.j,'ok'),'ok')
        self.assertEqual(w.evidence(self.j),'ok')
        self.assertFalse(w.git(root,'status','--porcelain'))
        self.assertFalse((self.dev/'out').exists() or (self.repo/'out').exists())
        (root/'out/km-review'/self.j['grant']/'candidate.txt').write_text('err')
        self.assertRaises(ValueError,w.evidence,self.j,'ok')
    def test_scope(self):
        self.assertRaises(ValueError,w.pin,self.j,{'projectWorkspaceId':self.rec['ids']['original']})
        self.rows[0]['setupCommand']='blocked'
        self.assertRaises(ValueError,w.pin,self.j,{})
        self.assertRaises(ValueError,w.path,'../app','review')
    def test_route(self):
        w.pin(self.j,{})
        row=dict(status='backlog',workspaceBindingRevision=0)
        def remote(url,data=None,method=None):
            if url.endswith('/workspaces'):return self.rows
            if method:
                self.assertEqual(method,'PATCH')
                self.assertEqual(data,{'projectWorkspaceId':self.rec['ids']['development']})
                self.assertNotIn('projectWorkspaceId',row)
                row.update(data)
            return row
        self.mock.side_effect=remote
        w.admission(self.j,row)
        w.admission(self.j,row)
        self.assertEqual(row['status'],'backlog')
        self.assertRaises(ValueError,w.admission,self.j,dict(status='todo',workspaceBindingRevision=2))
        self.assertEqual(w.review_fields(self.j)['projectWorkspaceId'],self.rec['ids']['review'])
        self.assertRaises(ValueError,w.execution,self.j,{'contextSnapshot':{'paperclipWorkspace':{'cwd':str(self.dev)}}},True)

if __name__=='__main__':unittest.main()
