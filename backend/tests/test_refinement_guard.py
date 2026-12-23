import numpy as np
from PIL import Image
import pytest
from app.refinement_guard import split_rules,_subset,select_patch
from app.visual_rsi import render_html_to_png_and_metrics


def test_partition_order_and_no_partial_at_rules():
    patch="/* group */ .good{color:red}\n.bad{display:none}"
    assert "".join(split_rules(patch))==patch
    assert not split_rules("@media (max-width:300px){b{opacity:0}}")
    assert not split_rules("h1{color:red} bad")
    delta=np.zeros((200,420),dtype=float)
    delta[30:80,30:80]=-20
    delta[20:130,260:380]=45
    assert _subset(split_rules(patch),[[[28,26,60,60]],[[220,20,150,100]]],delta)==[split_rules(patch)[0]]


@pytest.mark.asyncio
async def test_bad_group_removed_good_group_retained_and_old_files_untouched(tmp_path):
    body='<div id="info">Account</div><button>Export</button>'
    css="""html,body{margin:0;width:800px;height:480px;background:#202939}
    div,button{position:absolute;top:105px;width:194px;height:88px;color:white;font:28px Arial;
    background:#225d79;border:0} #info{left:55px}button{left:505px}"""
    def markup(html,style):
        return '<!doctype html><head><style>'+style+'</style></head><body>'+html+'</body>'
    old=tmp_path/'old.png'
    target=tmp_path/'goal.png'
    good='#info{left:115px}'
    bad='button{top:335px}'
    for p,s in [(old,css),(target,css+good)]:
        audit=await render_html_to_png_and_metrics(markup(body,s),p,viewport_w=800,viewport_h=480)
        assert audit.available
    before=old.read_bytes()
    choice=await select_patch(body,css,body,css+good+bad,markup,target,before,800,480)
    assert choice.html==body and choice.css==css+good and choice.count==1
    assert old.read_bytes()==before
    choice=await select_patch(body,css,body,css+bad,markup,target,before,800,480)
    assert choice.count==0 and choice.css==css and choice.html==body
    assert await select_patch(body,css,body,"not an override",markup,target,before,800,480) is None


@pytest.mark.asyncio
async def test_skip_when_input_sizes_dont_match(tmp_path):
    image=tmp_path/'source.png'
    Image.new('RGB',(100,120)).save(image)
    assert await select_patch("a","s","a","ss",None,image,image.read_bytes(),800,480) is None
