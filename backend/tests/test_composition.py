"""Synthetic, scene-independent checks for the composition harness."""
from types import SimpleNamespace
import cv2
import numpy as np
from PIL import Image

from app.matching import source_match as sm
from app.matching.composite_fit import blur_candidates
from app.layers.frame_fit import frame_proposals
from app.rendering.ink_fit import propose
from app.layers.layer_scene import rich_runs
from app.layers.layer_type import locate_lines
from app.rendering.mirror_fit import reflections
from app.matching.sparse_pose import locate


def test_clipped_illustration_does_not_blur_labels():
    rng=np.random.default_rng(47)
    shown=rng.integers(30,220,(620,860,3),np.uint8)
    goal=shown.copy()
    goal[180:240]=cv2.GaussianBlur(shown[180:240],(15,15),5)
    layer=dict(x=-12,y=0,w=222,h=240)
    assert blur_candidates([layer],goal,shown)
    assert not blur_candidates([layer],goal,shown,[(60,180,81,206)])
    assert not blur_candidates([layer],shown,shown)


def test_sparse_crop_and_negative_examples():
    rng=np.random.default_rng(7)
    texture=np.zeros((220,312,4),np.uint8)
    for x,y in rng.integers([15,10],[295,212],(150,2)):
        cv2.circle(texture,(x,y),5,(205,218,244,134),-1)
    bright=texture[:,:,:3].astype(float)*texture[:,:,3:]/255.
    scene=np.full((480,650,3),26,np.uint8)
    scene[145:355,140:390]+=cv2.resize(bright,(624,440))[80:290,100:350].astype(np.uint8)
    box=dict(x=140,y=145,w=250,h=210)
    matches=locate(texture,box,scene)
    assert matches
    q,x,y,w,h=matches[0]
    assert q>.5 and abs(x+100)<25 and abs(y+80)<22
    assert not locate(texture,box,np.zeros_like(scene))
    texture[:,:,3]=255
    assert not locate(texture,box,scene)


def test_mirror_requires_measured_reflection():
    image=np.zeros((400,600,3),np.uint8)
    image[130:250,105:241]=[50,134,171]
    node=dict(x=105,y=130,w=136,h=120,sel='img')
    assert not reflections(image,image,[node])
    ref=image.copy()
    ref[258:296]=image[212:250][::-1]*(.42*np.linspace(1,0,38))[:,None,None]
    rules=reflections(ref,image,[node])
    assert rules and 'reflect:below 8px' in rules[0]
    assert not reflections(ref,image,[dict(node,reflection=True)])


def test_precise_ink_translation_and_no_op():
    a=np.zeros((200,340),np.uint8)
    cv2.putText(a,'matrix',(65,110),cv2.FONT_HERSHEY_SIMPLEX,1,240,2)
    node=dict(box=[60,74,134,46],f=31,plain=True,tr=[0,0],sel='span')
    blank=np.zeros_like(a)
    assert not propose(a,blank,a,[node])
    patch=propose(a,blank,np.roll(a,(-3,6),axis=(0,1)),[node])
    assert patch and 'translate:6.00px -3.00px' in patch[0][0]


def test_do_not_merge_repeated_images(monkeypatch,tmp_path):
    src=tmp_path/'sample.png'
    Image.fromarray(np.random.default_rng(21).integers(0,255,(120,120,3),np.uint8)).save(src)
    monkeypatch.setattr(sm,'get_nas_element_image_variant_path',lambda *a:src)
    box=dict(x=100,y=50,w=120,h=120)
    a={'id':'a','image_hash':'a','name':'a'}
    b={'id':'b','image_hash':'b','name':'b'}
    def instance(x):
        return dict(element_kind='texture',matched_element_id='a',rect=dict(box,x=x),name='source')
    items=[instance(100),instance(400)]
    sm._whole_instances(items,{'a':(a,box,.40),'b':(b,box,.81)},None)
    assert [it['matched_element_id'] for it in items]==['b','a']
    items=[instance(100),instance(400)]
    sm._whole_instances(items,{'a':(a,box,.72),'b':(b,box,.81)},None)
    assert [it['matched_element_id'] for it in items]==['a','a']


def test_ink_selection_requires_unique_matching_lines():
    row={'role':'TEXT','rect':[121,57,280,38],'text':'See this label'}
    lines=[['See this',117,62,130,23,'#fff'],['label',117,95,80,22,'#fff']]
    assert len(list(locate_lines([row],lines)))==1
    assert not list(locate_lines([row],lines*2))
    html=rich_runs('two',3,[dict(start=4,end=6,color='blue')],dict(blue=['#5588FF']))
    assert html.startswith('t<span') and '#5588FF' in html and 'wo</span>' in html


def test_nested_frame_requires_measured_edges():
    root=dict(id='P',rect=[0,0,840,640],parent='',role='FRAME')
    child=dict(id='Q',parent='P',role='FRAME',rect=[72,120,650,318],contains_image=True)
    scene=SimpleNamespace(spec=[root,child],plans={'P':root,'Q':child})
    img=np.zeros((640,840,3),np.uint8)
    assert not list(frame_proposals(scene,img))
    img[108:426,72:722]=145
    proposals=list(frame_proposals(scene,img))
    assert proposals and 'translate:0px -12px' in proposals[0][1]
