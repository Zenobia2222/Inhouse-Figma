import pytest

from app.prototype import attach, clean, generate
from app.validator import validate_html_artifact

def test_untrusted_content_and_references():
    rows=[[0,-1,'button','Name','Open',[0,0,110,40],1,0]]
    actions,missing=clean({'actions':[dict(id=0,kind='details',label='Test',
               detail='</script><script>alert(1)</script>'),dict(id=99,kind='confirm',label='Orphan')]},rows)
    assert missing==['Orphan']
    out=attach('<html><body><button>Open</button></body></html>',actions)
    assert out.count('</script>')==1 and '<script>alert' not in out
    assert validate_html_artifact(out,asset_resolver=lambda _:None).ok

def test_invalid_and_duplicate_bindings():
    rows=[[1,-1,'button','A','A',[0,0,5,5],1,0],[2,-1,'button','B','B',[6,0,5,5],1,0]]
    actions,missing=clean(dict(actions=[dict(id=1,label='A',kind='dismiss',target=20),
      dict(id=2,label='B',kind='eval')]),rows)
    assert not actions and missing
    assert attach('example',[])=='example'

@pytest.mark.asyncio
async def test_real_state_changes(monkeypatch):
    from app.layers import layer_review
    html='<!DOCTYPE html><body><button>Store</button><button>Choice</button><button>Small</button><button>Read</button><button>Buy</button><section><button>Close</button></section></body>'
    async def fake(*args):
        return dict(actions=[
            dict(id=0,kind='confirm',label='Store',result='Stored'),
            dict(id=1,kind='toggle',label='Choice'),
            dict(id=2,kind='select',label='Small',group='size'),
            dict(id=3,kind='details',label='Read',detail='Excerpt'),
            dict(id=4,kind='add',label='Buy',price=7.8,item='Album'),
            dict(id=6,kind='dismiss',label='Close',target=5)])
    monkeypatch.setattr(layer_review,'request_json',fake)
    report=await generate(html,700,450,('','','test',''))
    assert report['status']=='partial' and len(report['actions'])==6,report
    assert {x['scope'] for x in report['limited']}=={'press_only','selection_only','switch_only'}

@pytest.mark.asyncio
async def test_obscured_control_does_not_pass(monkeypatch):
    from app.layers import layer_review
    async def fake(*args):
        return dict(actions=[dict(id=0,kind='toggle',label='Action')])
    monkeypatch.setattr(layer_review,'request_json',fake)
    html='<body><button>Action</button><div style="position:fixed;inset:0"></div></body>'
    report=await generate(html,300,300,('','','test',''))
    assert not report['passed'] and not report['actions'] and len(report['attempts'])==2,report

def test_mastergo_native_source():
    from app.layers.design_audit import inspect_source
    from app.layers.layer_scene import Scene
    root=dict(id="7:19",type="FRAME",name="Page",layoutStyle=dict(width=600,height=400))
    scene=Scene(dict(nodes=[root],styles={}),{})
    row=dict(id="7:19",parent=None,local=[0,0,600,400],matrix=[1,0,0,1],opacity=1,blend="normal",images=0,paths=0)
    assert not inspect_source(scene,[row])["mismatches"]
    row.update(local=[3,0,600,400],opacity=.8)
    assert {x["field"] for x in inspect_source(scene,[row])["mismatches"]}=={"local_xywh","opacity"}


@pytest.mark.asyncio
async def test_list_and_theme(monkeypatch):
    from app.layers import layer_review
    html='<body><button>Contrast</button><button>Visible</button><article><button>Pin</button><button>Delete</button></article></body>'
    async def fake(*args):
        return dict(actions=[
            dict(id=0,kind='theme',label='Contrast'),
            dict(id=1,kind='filter',group='pin',mode='on',label='Visible'),
            dict(id=3,kind='toggle',label='Pin',owner=2,group='pin',on=False),
            dict(id=4,kind='remove',label='Delete',target=2)])
    monkeypatch.setattr(layer_review,'request_json',fake)
    report=await generate(html,700,450,('','','test',''))
    assert report['passed'] and len(report['actions'])==4,report

def test_nested_bitmap_paint_and_font():
    from app.layers.layer_scene import Scene,needed
    from PIL import Image
    import io
    png=io.BytesIO()
    Image.new('RGB',(40,30),'red').save(png,'PNG')
    root=dict(id="6:3",type="FRAME",layoutStyle=dict(width=640,height=360),
      children=[dict(id="6:4",type="PATH",layoutStyle=dict(width=88,height=50),
        path=[dict(data="M0 0H88V50Z",fill="texture")]),
        dict(id="6:5",type="TEXT",layoutStyle=dict(width=80,height=30),text=[dict(text="A",font="family")])])
    scene=dict(nodes=[root],styles={"texture":{"value":[{"url":"https://image-resource.mastergo.com/unit.png"}]},
                                   "family":{"value":{"family":"Test_Inter"}}})
    assert list(needed(scene))==[("texture",0)]
    model=Scene(scene,{("texture",0):png.getvalue()})
    model.rects={}
    html=model.render(inline=True)
    assert "url(data:image/png;base64," in html and "font-family:'Test_Inter'" in html
    assert model.plans['6:4']['image']

@pytest.mark.asyncio
async def test_source_relations_and_forms(monkeypatch):
    from app.layers import layer_review
    from app.interaction.action_contract import requirements
    html="""<!doctype html><body>
      <div role="tablist"><button role="tab" aria-controls="one" aria-selected="true">Notes</button>
      <button role="tab" aria-controls="two" aria-selected="false">Archive</button></div>
      <div role="tabpanel" id="one">Open</div><div role="tabpanel" id="two" hidden>Old</div>
      <button aria-expanded="false" aria-controls="help">Help</button><aside id="help" hidden>Hint</aside>
      <button aria-expanded="true" aria-controls="links">Links</button><aside id="links">Parents</aside>
      <form><input type="email" required><button type="submit">Send</button></form>
      <a href="#one">Top</a></body>"""
    calls=[]
    async def fake(channel,images,prompt,limit):
        calls.append(prompt)
        return dict(actions=[])
    monkeypatch.setattr(layer_review,'request_json',fake)
    req=requirements('demo',{'elements':[{'name':'X','interaction_desc':'safe description','bbox_rel':{'x_pct':32},'local_path':'SECRET_PATH'}]})
    report=await generate(html,760,500,('','','test',''),hints=req)
    assert calls and 'safe description' in calls[0] and '32' in calls[0] and 'SECRET_PATH' not in calls[0]
    assert report['passed'] and report['explicit_controls']==6,report
    assert any(t['journey']=='invalid_correct_submit_undo' for t in report['checks'])


@pytest.mark.asyncio
async def test_unrelated_form_and_fake_step_do_not_pass(monkeypatch):
    from app.layers import layer_review
    html='<body><button>Send</button><div>Empty</div><button>Next</button><span>1/1</span></body>'
    async def fake(*args):
        return dict(actions=[dict(id=0,label='Send',kind='form',target=1),
          dict(id=2,label='Next',kind='step',target=3)])
    monkeypatch.setattr(layer_review,'request_json',fake)
    report=await generate(html,640,320,('','','test',''))
    assert not report['passed'] and not report['actions'],report
    assert {x['error'] for x in report['checks']}=={'missing_fields','counter_not_changed'}

@pytest.mark.asyncio
async def test_reject_removing_entire_page(monkeypatch):
    from app.layers import layer_review
    async def fake(*args):
        return dict(actions=[dict(id=1,kind='dismiss',target=0,label='Close')])
    monkeypatch.setattr(layer_review,'request_json',fake)
    result=await generate('<body><main><button>Close</button></main></body>',360,220,('','','test',''))
    assert not result['actions']
    assert result['attempts'][0]['checks'][0]['error']=='would_hide_document_or_unrelated_panel'

@pytest.mark.asyncio
async def test_decorative_layer_should_not_consume_clicks(monkeypatch):
    from app.layers import layer_review
    from app.layers.layer_scene import Scene
    async def fake(*args):
        return dict(actions=[dict(id=1,kind='toggle',label='Choose')])
    monkeypatch.setattr(layer_review,'request_json',fake)
    html=Scene({'styles':{},'nodes':[{'id':'1:1','type':'FRAME','layoutStyle':{'width':320,'height':160},
        'children':[{'id':'1:2','type':'FRAME','layoutStyle':{'width':120,'height':90}},
                    {'id':'1:3','type':'LAYER','layoutStyle':{'width':130,'height':90}}]}]},{}).render()
    report=await generate(html,320,160,('','','test',''))
    assert len(report['actions'])==1 and report['checks'][0]['ok']
