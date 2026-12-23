import pytest
from app.prototype import generate,attach
from app.layers import layer_review

@pytest.mark.asyncio
async def test_native_buttons_are_interactive_without_a_second_model(monkeypatch):
    def forbidden(*a,**kw):
        raise AssertionError("No classification for native buttons")
    monkeypatch.setattr(layer_review,"request_json",forbidden)
    html="""<body><button>Go</button><button disabled>Skip</button>
    <button aria-label="More" aria-controls="info" aria-expanded="true">+</button>
    <div id="info">Details</div><div data-pf-role="button">View</div>
    <span>Text only</span><div role="button" aria-disabled="true">Skip</div></body>"""
    r=await generate(html,800,480,("","","unused",""),joint={"native_only":True})
    assert r['mode']=='native_controls'
    assert sorted(x['kind'] for x in r['actions'])==['disclose','press','press'],r
    assert r['initial_unchanged']
    assert all(t['ok'] for t in r['checks'])
    rendered=attach(html,r['actions'])
    assert not any(x in rendered for x in ['showModal','alert(','confirm(','position:fixed','data-pf-local'])
