"""Check the active board contract without modifying an installed instance."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import board as b

def specimen():
    return dict(version=2,status=[dict(project=repo,id='NOW-'+prefix,revision=1,title=name,facts=['样例'])
                  for repo,(prefix,name) in b.AREAS.items()],
                orders=[dict(id='LIB-01',project='corelib',revision=1,title='示例工单',
                             now='适用范围待核实',target='例证可辨义',first='核对例证',
                             checks=['独立辨认'],refs=['corelib/example'],priority='P0',depends=[],
                             docs=['corelib/docs/README.md:1-2'])])

def validate(doc):
    return b.current_cards(doc,{'corelib/example'})

@pytest.mark.parametrize('field,value',[('state','blocked'),('dispatch',True),('first',' '),
    ('checks',[]), ('refs',['missing']), ('id','APP-12'),('revision',True),('target','核对例证')])
def test_reject_invalid_order(field,value):
    doc=specimen()
    doc['orders'][0][field]=value
    with pytest.raises(ValueError):validate(doc)

def test_unique_roles_and_orders():
    for field in ('status','orders'):
        doc=specimen()
        doc[field].append(deepcopy(doc[field][0]))
        with pytest.raises(ValueError):validate(doc)
    doc=specimen()
    doc['status'].pop()
    with pytest.raises(ValueError):validate(doc)
    doc=specimen()
    doc['orders'].clear()
    assert len(validate(doc))==3

def test_source_contract():
    doc=json.loads((b.HERE.parent/'config/current-board.json').read_text('utf8'),object_pairs_hook=b.unique)
    keys={q for row in doc['orders'] for q in row['refs']}
    cards=b.current_cards(doc,keys)
    assert {row['state'] for row in cards.values()} <= {'current','open'}
    assert sum(row['kind']=='status' for row in cards.values())==3

def test_no_legacy_and_no_stale_export(tmp_path):
    folder=tmp_path.resolve()/'board'
    doc=specimen()
    with b.database(folder,'new') as c:b.plan(c,{},validate(doc),'init')
    with b.database(folder,'rw') as c:
        b.note(c,'corelib/LIB-01',1,'旧修订备注')
        with pytest.raises(ValueError):b.plan(c,{},validate(doc),'diff',register={})
        doc['orders'][0]['first']='先查原始出处'
        assert b.plan(c,{},validate(doc),'diff')['conflict']==['corelib/LIB-01']
        doc['orders'][0]['revision']=2
        for change in ('revise','withdraw'):
            if change=='withdraw':doc['orders'].clear()
            items=validate(doc)
            preview=b.plan(c,{},items,'diff')
            b.plan(c,{},items,'sync',preview['expected'])
            snap=b.fetch(c)
            assert len(snap['notes'])==1 and not b.visible(snap)['notes']
            assert len(b.visible(snap)['cards'])==len(items)
            assert snap['paused'] and not snap['dispatch']
    page=b.export(folder).read_text('utf8')
    assert '旧修订备注' not in page and '示例工单' not in page
    assert '目标工单' in page and '当前状态' in page


@pytest.mark.parametrize('field,value',[
 ('priority','P3'),('depends',['corelib/LIB-01']),('depends',['app/APP-15']),
 ('depends',['app/NOW-APP']),('docs',['corelib/docs/../example.md:1']),
 ('docs',[]),('docs',['../example.md:2']),('docs',['corelib/docs/test.md:0'])])
def test_order_contract(field,value):
    doc=specimen()
    doc['orders'][0][field]=value
    with pytest.raises(ValueError):validate(doc)

def test_dependency_order():
    doc=specimen()
    a=doc['orders'][0]
    dep=dict(a,project='app',id='APP-01',title='应用主线')
    doc['orders'].insert(0,dep)
    dep['depends']=['corelib/LIB-01']
    snap=dict(cards=[dict(c,orphan=False) for c in validate(doc).values()],notes=[])
    shown=b.visible(snap)
    assert [(c['id'],c['level']) for c in shown['cards'] if c['kind']=='order']==[('LIB-01',1),('APP-01',2)]
    assert 'level' not in snap['cards'][0]
    a['priority']='P1'
    with pytest.raises(ValueError):validate(doc)
    a['priority']='P0'
    a['depends']=['app/APP-01']
    with pytest.raises(ValueError):validate(doc)
    a['depends']=[]
    dep['depends']*=2
    with pytest.raises(ValueError):validate(doc)
