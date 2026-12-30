"""No production data or work. Exercise an independent, short-lived, synthetic database."""
import copy, http.client, json, sqlite3, sys, tempfile, unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import board as b

class Baseline(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir=Path(self.temp.name).resolve()/'board'
        self.rows=[dict(project='app',kind='goal',title='合成目标',id='T1',owner='模拟岗',revision=1,spec='docs/spec.md',state='gap',criteria=['T1@1'],depends=[],detail='仅测试')]
        self.pins={'app':'a','corelib':'c','builder':'b'}
        self.items=b.validate(self.rows)
        with b.database(self.dir,'new') as c:b.plan(c,self.pins,self.items,'init')

    def test_readonly(self):
        f=self.dir/'baseline.sqlite3'
        raw=f.read_bytes()
        self.assertFalse(b.view(self.dir)['dispatch'])
        self.assertTrue(b.view(self.dir)['paused'])
        b.export(self.dir)
        self.assertEqual(raw,f.read_bytes())
        with self.assertRaises(ValueError):
            with b.database(self.dir,'new'):pass
        with self.assertRaises(ValueError):b.safe_folder(b.ROOT/'builder'/'board')
        with self.assertRaises(sqlite3.IntegrityError):
            with b.database(self.dir,'rw') as c:c.execute('UPDATE control SET paused=0,dispatch=1')

    def test_validation(self):
        for change in [{'depends':['app/T1']},{'depends':['app/missing']},{'state':'verified'},
                       {'spec':'docs/../../bad.md'},{'kind':'task'},{'revision':False}]:
            with self.assertRaises(ValueError):b.validate([dict(self.rows[0],**change)])
        with self.assertRaises(ValueError):b.validate(self.rows*2)

    def test_merge(self):
        with b.database(self.dir,'rw') as c:b.note(c,'app/T1',1,'保留')
        def run(items,mode='diff',token=None):
            with b.database(self.dir,'ro' if mode=='diff' else 'rw') as c:return b.plan(c,self.pins,items,mode,token)
        first=run(self.items)
        self.assertEqual(first['changed'],[])
        new=copy.deepcopy(self.items)
        new['app/T1']['detail']='规格变化'
        self.assertEqual(run(new)['conflict'],['app/T1'])
        with self.assertRaises(ValueError):run(new,'sync',run(new)['expected'])
        new['app/T1']['revision']=2
        with self.assertRaises(ValueError):run(new,'sync',first['expected'])
        plan=run(new)
        run(new,'sync',plan['expected'])
        with self.assertRaises(ValueError):run(new,'sync',plan['expected'])
        self.assertEqual(run(new)['changed'],[])
        run({},'sync',run({})['expected'])
        data=b.view(self.dir)
        self.assertTrue(data['cards'][0]['orphan'])
        self.assertEqual(data['notes'][0]['note'],'保留')

    def test_api(self):
        called=[]
        def drive(url):
            origin,secret=url.split('/#')
            port=int(origin.rsplit(':',1)[1])
            def send(path,payload,authorization=True,local=True,method='POST'):
                with closing(http.client.HTTPConnection('127.0.0.1',port,timeout=5)) as c:
                    c.request(method,path,None if method=='GET' else b.encode(payload).encode(),{'Origin':origin if local else 'null',
                        'Content-Type':'application/json','Authorization':'Bearer '+secret if authorization else ''})
                    r=c.getresponse()
                    return r.status,r.read()
            status,shell=send('/',{},False,method='GET')
            self.assertEqual(status,200)
            self.assertNotIn('合成目标'.encode(),shell)
            self.assertEqual(send('/view',{},False)[0],403)
            self.assertEqual(send('/view',{},local=False)[0],403)
            self.assertEqual(send('/claim',{})[0],404)
            self.assertEqual(send('/note',dict(key='app/T1',revision=2,text='x'))[0],409)
            for _ in range(2):
                self.assertEqual(send('/note',dict(key='app/T1',revision=1,text='</script><test>'))[0],200)
            data=json.loads(send('/view',{})[1])
            self.assertEqual(len(data['notes']),1)
            self.assertTrue(data['paused'] and not data['dispatch'])
            self.assertNotIn('</script><test>',(self.dir/'index.html').read_text('utf8'))
            called.append(True)
        original_server=b.HTTPServer
        class TestServer(original_server):
            def serve_forever(server,*args,**kw):
                t=Thread(target=lambda:original_server.serve_forever(server,poll_interval=.03),daemon=True)
                t.start()
                try:drive(capture[0])
                finally:server.shutdown();t.join(4)
        capture=[]
        with patch.object(b,'HTTPServer',TestServer),patch.object(b.webbrowser,'open',side_effect=lambda url:capture.append(url) or True):
            b.serve(self.dir)
        self.assertEqual(called,[True])

if __name__=='__main__':unittest.main(verbosity=2)
