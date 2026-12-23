"""Trial batched static refinements before writing them to the workspace."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import re
import time

import cv2
import numpy as np
from playwright.async_api import async_playwright

from app.rendering.css_calibrator import _prep_reference_eval, _score_png_bytes
from app.visual_rsi import _RENDER_SEMAPHORE, discover_chromium_executable


@dataclass
class Choice:
    html: str
    css: str
    score: float
    count: int
    trials: int = 0
    feedback: str = ""


def split_rules(patch):
    """Keep exact source text. Nested rules, escapes and incomplete CSS are atomic."""
    if len(patch) > 24000 or re.search(r"[@\\<]", patch):
        return []
    rules = []
    start = 0
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", patch):
        if m.start() != start or not m[1].strip():
            return []
        rules.append(m[0])
        start = m.end()
    if patch[start:].strip() or len(rules) > 55:
        return []
    return rules


_PROBE = """async css=>{
    await document.fonts.ready;
    const style=document.head.lastElementChild;
    style.textContent=css;
    const boxes=[];
    for(const rule of style.sheet.cssRules){
        if(rule.type!==1)return [];
        let nodes;
        try {nodes=document.querySelectorAll(rule.selectorText.replace(/::?(before|after)\\b/g,''))}
        catch(e){return []}
        if(nodes.length>60)return [];
        boxes.push([...nodes].map(e=>{
            const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height].map(Math.round)
        }));
    }
    return boxes;
}"""


def _loss(reference, rendered):
    a = cv2.absdiff(reference, rendered).astype(np.float32)
    gray = cv2.cvtColor(rendered, cv2.COLOR_RGB2GRAY)
    goal = cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY)

    def edges(im):
        return im.astype(np.float32) - cv2.GaussianBlur(im, (0, 0), 2)

    return a.mean(2) + 2 * np.abs(edges(goal) - edges(gray))


def _worse_regions(delta):
    rows, cols = delta.shape
    grid = cv2.resize(delta, (24, 16), interpolation=cv2.INTER_AREA)
    return [
        (x * cols // 24, y * rows // 16, (x + 1) * cols // 24, (y + 1) * rows // 16)
        for y, x in zip(*np.where(grid > 5))
    ]


def _subset(rules, boxes, delta):
    """Remove selectors associated with a measured regression, keeping cascade order."""
    if len(rules) != len(boxes):
        return []
    h, w = delta.shape
    kept = []
    for css, group in zip(rules, boxes):
        total = 0.0
        area = 0
        for x, y, bw, bh in group:
            pad = 8
            tile = delta[max(0, y - pad) : max(0, y + bh + pad), max(0, x - pad) : max(0, x + bw + pad)]
            total += float(tile.sum())
            area += tile.size
        if area and total < -0.04 * area:
            kept.append(css)
    return kept


def _region_batches(rules, boxes, width, height):
    """Trial intact CSS rules grouped by their visible targets, in cascade order."""
    if not rules or len(rules) != len(boxes):
        return []
    regions = {}
    for rule, group in zip(rules, boxes):
        cells = {(int(3*(x + w/2)/width), int(3*(y + h/2)/height))
                 for x, y, w, h in group if w > 0 and h > 0}
        if len(cells) == 1:
            regions.setdefault(next(iter(cells)), []).append(rule)
    return [batch for batch in regions.values() if len(batch) < len(rules)][:4]


def _diagnosis(bad, loss, gain, changed):
    if not changed:
        return "截图无变化，检查选择器、已有 !important 规则和 HTML 替换是否生效"
    if bad:
        return "局部变差，避免重复移动这些区域（左上和右下坐标）" + str([tuple(map(int, box)) for box in bad[:3]])
    if loss >= 0:
        return "颜色与边缘综合误差没有下降，检查遮挡、透明度和偏移方向"
    return f"像素分变化 {gain:+.3f}，未达到保留条件"


def _rank_groups(rules, boxes, delta):
    """Order intact selector groups by spatial evidence in the complete patch."""
    if not rules or len(boxes) != len(rules):
        return []
    h,w=delta.shape
    groups={}
    for i,group in enumerate(boxes):
        if not group:
            continue
        # Keep changes to the same node together, including ::before and ::after.
        key=tuple(sorted(tuple(b) for b in group))
        groups.setdefault(key,[]).append(i)
    parts=[]
    for key,indices in groups.items():
        potential=0.
        for x,y,bw,bh in key:
            l,t=max(0,x-14),max(0,y-14)
            r,b=min(w,x+bw+14),min(h,y+bh+14)
            if r<=l or b<=t:
                continue
            area=delta[t:b,l:r]
            potential+=float(np.maximum(-area,0).sum()-.65*np.maximum(area,0).sum())/max(1.,area.size**.45)
        parts.append((potential,tuple(indices)))
    return [ids for _,ids in sorted(parts,reverse=True)]


async def select_patch(old_html, old_css, new_html, new_css, preview, ref_path, previous, width, height):
    """Ablate patch groups without reloading assets. Accept only a re-rendered combination."""
    if not new_css.startswith(old_css) or width*height>5_000_000:
        return None
    patch=new_css[len(old_css):]
    rules=split_rules(patch) or [patch]
    data=await asyncio.to_thread(_prep_reference_eval,ref_path,width,height)

    def decode(png):
        return cv2.imdecode(np.frombuffer(png,np.uint8),cv2.IMREAD_COLOR)[:,:,::-1].copy()
    orig=decode(previous)
    ref=decode(ref_path.read_bytes())
    if orig.shape[:2]!=(height,width) or ref.shape!=orig.shape:
        return None
    old_loss=_loss(ref,orig)
    initial=await asyncio.to_thread(_score_png_bytes,previous,*data)
    best=Choice(old_html,old_css,initial,0)
    tried=0
    failures=[]
    async with _RENDER_SEMAPHORE, async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path=discover_chromium_executable(),args=['--disable-gpu','--disable-dev-shm-usage'])
        start=time.monotonic()
        try:
            page=await browser.new_page(viewport={'width':width,'height':height},java_script_enabled=False)
            await page.route('**/*',lambda route:route.abort())
            cdp=await page.context.new_cdp_session(page)
            for html in dict.fromkeys((new_html,old_html)):
                if time.monotonic()-start>14:
                    break
                doc=await asyncio.to_thread(preview,html,old_css)
                if not doc:
                    continue
                await page.set_content(doc,wait_until='load',timeout=6500)
                await page.evaluate("""()=>{
                    const style=document.head.appendChild(document.createElement('style'));
                    style.textContent="*{transition:none!important;animation:none!important}";
                    document.head.appendChild(document.createElement('style'));
                }""")
                deadline=start+(8.5 if html!=old_html else 15.)
                seen=set()
                chosen=()
                local_score=initial
                async def test(indices):
                    nonlocal tried,best,local_score,chosen
                    ids=tuple(sorted(set(indices)))
                    if ids in seen or tried>=24 or time.monotonic()>deadline:
                        return None
                    seen.add(ids)
                    css=''.join(rules[i] for i in ids)
                    if not css.strip() and html==old_html:
                        return None
                    boxes=await page.evaluate(_PROBE,css)
                    frame=await cdp.send('Page.captureScreenshot',{'format':'png','optimizeForSpeed':True})
                    png=base64.b64decode(frame['data'])
                    tried+=1
                    rendered=decode(png)
                    if rendered.shape!=orig.shape:
                        return None
                    delta=await asyncio.to_thread(lambda:_loss(ref,rendered)-old_loss)
                    bad=_worse_regions(delta)
                    loss=float(delta.mean())
                    score=initial
                    if loss<0 and not bad:
                        score=await asyncio.to_thread(_score_png_bytes,png,*data)
                        if score>local_score+.001:
                            chosen=ids
                            local_score=score
                        if score>best.score+.001:
                            best=Choice(html,old_css+css,score,max(1,len(ids)))
                    if not best.count:
                        reason=_diagnosis(bad,loss,score-initial,not np.array_equal(orig,rendered))
                        if reason not in failures:
                            failures.append(reason)
                    return boxes,delta
                everything=tuple(range(len(rules)))
                complete=await test(everything)
                if html!=old_html:
                    await test(())
                if not complete or len(rules)==1:
                    continue
                boxes,delta=complete
                if len(boxes)!=len(rules):
                    continue
                kept=_subset(rules,boxes,delta)
                if kept and len(kept)<len(rules):
                    await test([i for i,r in enumerate(rules) if r in kept])
                groups=_rank_groups(rules,boxes,delta)
                # Search a union of independent proposals in source order. A harmful
                # rule in the same screen region must not veto its useful neighbors.
                for group in groups[:13]:
                    if tried>=24 or time.monotonic()>deadline:
                        break
                    if set(group).issubset(chosen):
                        if len(chosen)>len(group):
                            await test([j for j in chosen if j not in group])
                    else:
                        await test(chosen+group)
                for batch in _region_batches(rules,boxes,width,height):
                    if tried>=24 or time.monotonic()>deadline:
                        break
                    await test(chosen+tuple(i for i,r in enumerate(rules) if r in batch))
        finally:
            await browser.close()
    if not tried:
        return None
    best.trials=tried
    if not best.count:
        best.feedback="；".join(failures[:2])
    return best
