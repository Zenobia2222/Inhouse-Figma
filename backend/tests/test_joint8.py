from app.interaction.joint_round import families,expand,lost,source_repairs,retain,narrow
from types import SimpleNamespace


def test_repeated_native_controls_need_distinct_siblings():
    def audit(start, rows):
        actions, parents = [], {}
        for parent, labels in enumerate(rows, start):
            for label in labels:
                node = start + len(actions)
                actions.append(dict(id=node, kind='press', native_check=True, label=label))
                parents[str(node)] = parent
        return dict(actions=actions, native_parents=parents)

    first = audit(1, [('Alice', 'Open'), ('Bob', 'Open')])
    assert not lost(first, audit(31, [('Bob', 'Open'), ('Open', 'Alice')]))
    assert lost(first, audit(31, [('Bob',), ('Alice', 'Open')])) == [('press', 'Open')]
    assert lost(first, audit(31, [('Bob',), ('Alice', 'Open', 'Open')]))
    ambiguous = audit(1, [('Open',), ('Open',)])
    assert len(lost(ambiguous, ambiguous)) == 2

def row(i,name,x):
    return [i,0,'div',name,'Item '+str(i),[x,42,92,60],0,2]

def test_siblings_and_action_are_different():
    rows=[row(i,'Tile_'+('busy' if i==3 else 'idle'),100*i) for i in range(1,6)]
    rows.append(row(9,'Submit',600))
    groups=families(rows)
    assert groups==[[1,2,3,4,5]]
    plan=dict(actions=[dict(id=9,kind='confirm')],groups=[dict(index=0,role='display',reason='static')])
    assert len(expand(plan,groups,rows,[])[0]['actions'])==1
    result,log=expand(plan,groups,rows,[],True)
    assert len(result['actions'])==6 and log[0]['added']==groups[0]
    assert result['actions'][0]['kind']=='confirm'
    assert not expand(plan,groups,rows,[4],True)[1][0]['added']

def test_uniform_dashboard_and_nested_controls_are_protected():
    rows=[row(i,'Summary',100*i) for i in range(1,4)]
    plan=dict(actions=[],groups=[])
    assert not expand(plan,families(rows),rows,[],True)[0]['actions']
    rows=[row(i,'Article/compact' if i!=3 else 'Article/full',100*i) for i in range(1,4)]
    rows.append([20,2,'button','Pay','Pay',[202,55,40,20],1,0])
    assert not expand(plan,families(rows),rows,[20],True)[0]['actions']

def test_action_regression_is_detected():
    a=dict(kind='confirm',id=1,source_key='A',label='ok')
    b=dict(kind='select',id=2,source_key='B',label='x')
    assert lost(dict(actions=[a,b]),dict(actions=[b]))==[('confirm','ok')]
    assert lost(dict(actions=[a,b]),dict(actions=[b,dict(a,label='confirm')]))==[]
    rows=[row(1,'A',0),row(2,'B',100)]
    assert retain([a],[b],rows,['','A','B'],[])==[a,b]
    assert retain([a],[b],rows,['','B','A'],[])==[b]

def test_large_container_must_not_be_the_button():
    panel=[0,-1,'div','panel','text',[0,0,100,100],0,2]
    action=dict(kind='confirm',id=0,label='Next')
    assert narrow([action],[panel],100,100)==([],['Next'])
    assert narrow([action],[panel,[1,0,'span','Next','Next',[5,5,44,16],0,0]],100,100)[0][0]['id']==1

def test_explicit_mask_is_preserved():
    a=dict(layoutStyle=dict(width=50,height=40),borderRadius='5px',fill='f')
    c=dict(id='child',type='PATH',layoutStyle=dict(width=90,height=40),path=[dict(transform='matrix(0,1,-1,0,4,5)')])
    frame=dict(id='f',children=[a,c],layoutStyle=dict(width=50,height=40))
    scene=SimpleNamespace(nodes=[(frame,1)])
    assert set(source_repairs(scene))=={'f','child'}
    a['mask']='outline'
    assert source_repairs(scene)=={}
    del a['mask']
    frame['clipsContent']=True
    assert source_repairs(scene)=={}

def test_reference_correction_requires_unique_label():
    from app.interaction.joint_round import align_labels
    rows=[row(1,'Module',0),row(2,'Send',110)]
    rows[1][4]='Send'
    data={'actions':[{'id':1,'kind':'confirm','label':'Send'}]}
    corrected,fixes=align_labels(data,rows)
    assert corrected['actions'][0]['id']==2 and fixes[0]['suggested']==1
    rows.append([3,0,'div','Send','Send',[212,42,92,60],0,2])
    assert not align_labels(data,rows)[1]

def test_rewrite_loses_ids_but_only_real_downgrades_count():
    from app.interaction.joint_round import regressions
    a=dict(kind='confirm',source_key='left',label='Confirm',result='Done',target=9)
    b=dict(kind='toggle',source_key='right',label='Switch')
    d=regressions(dict(actions=[a,b]),dict(actions=[dict(a,source_key='',target=None),dict(b,source_key='')]))
    assert d['missing']==[] and d['reduced']==[('confirm','Confirm')]
    assert d['matched_by_label']==['Confirm','Switch']
    assert len(lost(dict(actions=[b,b]),dict(actions=[dict(b,source_key='')])))==2

def test_repeated_captions_match_by_other_bound_controls_on_the_item():
    def row_actions(i,label):
        return [dict(kind='remove',label='Drop',target=i),dict(kind='toggle',label=label,owner=i)]
    first=dict(actions=row_actions(7,'a')+row_actions(14,'b'))
    assert not lost(first,dict(actions=row_actions(2,'b')+row_actions(17,'a')))
    assert ('remove','Drop') in lost(first,dict(actions=row_actions(2,'b')+row_actions(17,'c')))
