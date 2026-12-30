"""Offline document fixtures only. Never open a project board, browser or network."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import board as b

A = 'app/D0123456789AB'
L = 'corelib/D0123456789AB'
B = 'builder/DFEDCBA987654'
T = 'TABCDEF123456'


def tagged(ref, text):
    return text+'<!--km:'+ref.split('/')[1]+'-->'


def index(files, refs=(A, L, B), tables=None):
    rows = [dict(id='U01', project='app', spec=A, refs=list(refs))]
    return b.doc_ids.resolve(rows, {}, files, tables or {})


def docs():
    return [('app','docs/学习.md', tagged(A, '## 目标')),
            ('corelib','docs/教材.md', tagged(L, '| 说明 |')+'|'),
            ('builder','BOARD.md', tagged(B, '核对交付'))]


def test_moves_reorder_and_unrelated_deletion():
    old=docs()+[('app','docs/原文件.md','无引用')]
    new=docs()
    new[0]=('app','docs/新目录/改名.md','前言\n\n'+tagged(A,'## 目标')+'\n新增')
    new[1]=('corelib','docs/分册.md','前一行\n'+new[1][2])
    new[2]=('builder','README.md',new[2][2])
    assert set(index(old))==set(index(reversed(new)))
    assert index(new)[A]=='app/docs/新目录/改名.md:3'
    assert index(new)[B]=='builder/README.md:1'


def test_no_guess_on_missing_duplicate_or_example():
    with pytest.raises(ValueError,match='依据缺失'):
        index(docs()[1:]+[('app','docs/错行.md','同一行的另一项\n~~~\n'+tagged(A,'示例')+'\n~~~')])
    with pytest.raises(ValueError,match='编号重复'):
        index(docs()+[('app','docs/拷贝.md',tagged(A,'另一段'))])
    with pytest.raises(ValueError,match='空白'):
        index(docs()[1:]+[('app','README.md',tagged(A,''))])


def test_csv_row_moves_with_native_key():
    tables={'app':{T:dict(columns=['编号','说明'],examples=[])}}
    ref='app/'+T+'/R03'
    source=('app','docs/新表.csv','编号,说明\nR01,A\nR03,B\n')
    rev=('app','docs/迁移/表.csv','编号,说明\nR03,B\nR01,A\n')
    assert index(docs()+[source],[ref],tables)[ref].endswith(':3')
    assert index(docs()+[rev],[ref],tables)[ref].endswith(':2')
    with pytest.raises(ValueError,match='编号重复'):
        index(docs()+[source,rev],[ref],tables)
    with pytest.raises(ValueError,match='依据缺失'):
        index(docs()+[(*rev[:2],'编号,说明\nR01,A\n')],[ref],tables)


def test_index_upgrade_keeps_revision_notes_and_guards_business_edits(tmp_path):
    folder=tmp_path.resolve()/'board'
    key='app/APP-01'
    old={key:dict(kind='order',key=key,revision=1,docs=['app/docs/目标.md:2'],
                  target='保持位置',checks=['重开'],depends=[],refs=['app/U01'])}
    with b.database(folder,'new') as c:
        b.plan(c,{'app':'first'},old,'init')
    with b.database(folder,'rw') as c:
        b.note(c,key,1,'原备注')
    new={key:dict(old[key],docs=[A])}
    def apply(pins, hints):
        with b.database(folder) as c:
            preview=b.plan(c,pins,new,'diff',locations=hints)
            assert not preview['changed'] and not preview['conflict']
        with b.database(folder,'rw') as c:
            b.plan(c,pins,new,'sync',preview['expected'],locations=hints)
        with b.database(folder) as c:
            return b.fetch(c)
    first=apply({'app':'second'},{A:'app/docs/目标.md:2'})
    moved=apply({'app':'third'},{A:'app/docs/重排.md:55'})
    assert moved['locations'][A].endswith(':55')
    assert moved['digest']==first['digest']
    assert moved['notes']==first['notes'] and moved['notes'][0]['note']=='原备注'
    assert moved['paused'] and not moved['dispatch']
    for field,value in [('checks',['另一验标']),('target','另一目标'),('depends',['x']),('refs',['app/U02'])]:
        other=copy.deepcopy(new)
        other[key][field]=value
        with b.database(folder) as c:
            result=b.plan(c,{},other,'diff')
            assert result['conflict']==[key]
        with pytest.raises(ValueError,match='冲突'), b.database(folder,'rw') as c:
            b.plan(c,{},other,'sync',result['expected'])
    with b.database(folder) as c:
        assert b.fetch(c)==moved


def test_document_version_and_invalid_identifiers():
    for value in ['app/docs/标题.md:7','app/D1','D0123456789AB','../app/D0123456789AB',None]:
        assert not b.doc_ids.valid(value)
    assert all(map(b.doc_ids.valid,(A,L,B,'app/'+T+'/R02')))


def test_three_repo_worktree_and_locked_paths(tmp_path,monkeypatch):
    """Exercise source discovery and all three schemas, using only made-up files."""
    import json
    root=tmp_path.resolve()
    monkeypatch.setattr(b,'ROOT',root)
    repos={r:root/r for r in b.REPOS}
    for name,relative,text in docs():
        repo=repos[name]
        (repo/'.git').mkdir(parents=True)
        p=repo/relative
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text,encoding='utf8')
        ident={'app':A,'builder':B,'corelib':L}[name]
        row=dict(id='TEST',kind='goal',scope='gap',revision=1,title='样例',state='gap',owner='测试',
                 criteria=['TEST@1'],detail='样例',spec=ident,refs=[ident,A] if ident!=A else [A],
                 acceptance=['定位'],depends=[],parent='',aliases=[])
        (repo/'km-project.json').write_text(json.dumps(dict(schema_version=2,project=name,items=[row])))
    lock=dict(manifest=dict(projects=[dict(name=n,path=n,revision=n) for n in ['app','corelib']],
                            self=dict(path='builder')))
    (repos['builder']/'west.yml').write_text(json.dumps(lock))
    config=repos['builder']/'config'
    config.mkdir()
    current=dict(version=3,status=[dict(project=r,id='NOW-'+v[0],title=v[1],revision=1,facts=['当前'])
                                   for r,v in b.AREAS.items()],
                 orders=[dict(project='app',id='APP-01',revision=1,title='跨仓定位',now='准备',
                         target='位置正确',first='查原号',checks=['完整'],refs=['app/TEST'],
                         priority='P0',depends=[],docs=[A,L,B])])
    (config/'current-board.json').write_text(json.dumps(current))

    def git(repo,cmd,*args):
        if cmd=='status':return ''
        if cmd=='rev-parse':return repo.name
        if cmd=='ls-tree':return '\0'.join(p.relative_to(repo).as_posix() for p in repo.rglob('*') if p.is_file())
        if cmd=='show':return (repo/args[0].split(':',1)[1]).read_text('utf8').strip()
        raise AssertionError(cmd)
    monkeypatch.setattr(b,'git',git)
    pins,original,idx=b.sources()
    assert (original,idx)==b.document_sources(repos,working=True)
    old=repos['app']/'docs/学习.md'
    new=old.parent/'新目录/重排.md'
    new.parent.mkdir()
    new.write_text('新段落\n'+old.read_text('utf8'),encoding='utf8')
    old.unlink()
    _,after,locations=b.sources()
    assert after==original and locations[A].endswith('重排.md:2')
    assert (after,locations)==b.document_sources(repos,working=True)
    with pytest.raises(ValueError,match='依据缺失'):
        new.write_text('仅剩不相关的内容',encoding='utf8')
        b.sources()
