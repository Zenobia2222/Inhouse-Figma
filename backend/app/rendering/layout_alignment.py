"""Conservative DOM alignment for single-screen, static reconstructions."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from playwright.async_api import async_playwright

from app.rendering.css_calibrator import _prep_reference_eval, _score_png_bytes
from app.visual_rsi import _RENDER_SEMAPHORE, discover_chromium_executable

# Selectors contain only deterministic sibling indices. Never copy model text into CSS.
_MEASURE = """(includeSmall = false) => {
 const out=[];
 const selector = el => {
    let s='';
    while(el && el!==document.body) {
       const parent=el.parentElement;
       if(!parent) return '';
       s='>:nth-child('+(Array.prototype.indexOf.call(parent.children,el)+1)+')'+s;
       el=parent;
    }
    return 'body'+s;
 };
 for(const el of document.querySelectorAll('body *')){
    if (!(el instanceof HTMLElement)) continue;
    const r=el.getBoundingClientRect(), cs=getComputedStyle(el);
    const meter=r.width>=24 && r.height>=3 && r.height<=12 && r.width>=r.height*5 &&
        el.children.length===1 && !el.textContent.trim() && cs.overflow==='hidden';
    if(r.width<8||(!meter&&r.height<8)||cs.visibility==='hidden'||+cs.opacity===0) continue;
    const sel=selector(el);
    if(!sel || sel.length>200) continue;
    if(el.offsetParent && cs.position==='absolute' && cs.transform==='none' && cs.translate==='none' &&
       el.matches('button,[role=button]') && ['', '×','✕','✖','x','X','›','‹','❯','❮','>','<','〉','〈'].includes(el.textContent.trim()) &&
       r.width>=22 && r.width<=100 && Math.abs(r.width-r.height)<.25*r.width &&
       Number.isFinite(parseFloat(cs.left)+parseFloat(cs.top))){
        const p=el.offsetParent.getBoundingClientRect();
        if(p.width>=4*r.width && p.height>=3*r.height)
           {
             const glyph=el.textContent.trim();
             const direction='›❯>〉'.includes(glyph)?1:('‹❮<〈'.includes(glyph)?-1:0);
             const box=[r.x,r.y,r.width,r.height,p.x,p.y,parseFloat(cs.left),parseFloat(cs.top)];
             const radius=parseFloat(cs.borderTopLeftRadius);
             const circle=radius>=(cs.borderTopLeftRadius.endsWith('%')?49:0.48*r.width)
                && !el.children.length && cs.boxSizing==='border-box';
             if(!glyph)out.push({sel,symbol:box,circle});
             else out.push(direction?{sel,chevron:box,direction,circle}:{sel,cross:box,circle});
           }
    }
    if(cs.position==='absolute' && el.offsetParent &&
        (r.top>=innerHeight || r.left>=innerWidth) && (meter || el.matches('button,img,input,select') || el.querySelector('img,button,input,select') || el.textContent.trim())){
      const p=el.offsetParent.getBoundingClientRect();
      const props={};
      // A nested image may be authored in viewport coordinates on both
      // axes even when only one axis crosses the screen boundary.
      const cx=r.left-p.left+r.width/2, cy=r.top-p.top+r.height/2;
      const label=!el.children.length && el.textContent.trim() && r.width<=p.width && r.height<=p.height;
      const nested=(meter || label || el.matches('img[data-pf-role="texture"]')) &&
          cx>=p.left && cx<=p.right && cy>=p.top && cy<=p.bottom;
      if((r.top>=innerHeight || nested) && p.top>0 && p.top<innerHeight &&
          r.top-p.top>=0 && r.bottom-p.top<=innerHeight+2 && cs.top!=='auto')
          props.top=Math.round(parseFloat(cs.top)-p.top)+'px';
      if((r.left>=innerWidth || nested) && p.left>0 && p.left<innerWidth &&
          r.left-p.left>=0 && r.right-p.left<=innerWidth+2 && cs.left!=='auto')
          props.left=Math.round(parseFloat(cs.left)-p.left)+'px';
      if(Object.keys(props).length) out.push({sel,props});
    }
    if(r.height<8)continue;
    // Infer the blend mode from the asset border, then verify by rendering.
    if(el.matches('img[data-pf-role="texture"]') && el.complete &&
       el.naturalWidth>0 && Math.min(r.width,r.height)>=80 &&
       (cs.mixBlendMode==='screen' || cs.mixBlendMode==='normal')){
        try {
          const canvas=document.createElement("canvas");
          canvas.width=canvas.height=24;
          const ctx=canvas.getContext("2d");
          ctx.drawImage(el,0,0,24,24);
          const data=ctx.getImageData(0,0,24,24).data;
          let dark=0, opaque=0, total=0, bright=0;
          for(let i=0;i<576;i++){
            const val=Math.max(data[i*4],data[i*4+1],data[i*4+2]);
            if(val>180 && data[i*4+3]>250) bright++;
            if(i%24>0 && i%24<23 && i>=24 && i<552) continue;
            total++;
            if(data[i*4+3]>250) opaque++;
            if(val<12)dark++;
          }
          if(opaque===total && dark>total*.92 && bright>=6) {
            const blend={};
            if(cs.mixBlendMode==='normal') blend['mix-blend-mode']='screen';
            // drop-shadow follows alpha, so an opaque black mat casts a rectangular shadow.
            // Only propose removing standalone shadows. The browser must verify the change.
            if(/^drop-shadow\\((?:[^()]|rgba?\\([^()]*\\))*\\)$/.test(cs.filter))
              blend.filter='none';
            if(Object.keys(blend).length)out.push({sel,blend});
          }
          // A transparent stacking context isolates screen blending from
          // the actual background. Try blending the decoration group itself.
          if(opaque>=total*.97 && dark>=total*.88 && bright>=5){
             for(let group=el.parentElement;group&&group!==document.body;group=group.parentElement){
                const g=getComputedStyle(group);
                if(group.textContent.trim()||g.backgroundImage!=='none'||
                   g.backgroundColor!=='rgba(0, 0, 0, 0)'||g.mixBlendMode!=='normal'||
                   group.querySelector('input,textarea,select,video'))break;
                if((g.position!=='static'&&g.zIndex!=='auto')||g.isolation==='isolate'||
                   g.transform!=='none'||g.filter!=='none'||g.opacity<1||g.maskImage!=='none'){
                    const scope=selector(group);
                    if(scope&&scope.length<=200)out.push({sel:scope,groupBlend:{'mix-blend-mode':'screen'}});
                }
             }
          }
          if(opaque===total && dark<total*.2 && cs.mixBlendMode==='screen')
            out.push({sel,blend:{'mix-blend-mode':'normal'}});
        } catch(e) { /* No pixel access; retain existing style. */ }
    }
    // UA margins shift absolutely positioned headings and paragraphs.
    // Test their removal in the browser before accepting any change.
    if(el.matches('h1,h2,h3,h4,h5,h6,p,figure,blockquote,ul,ol,dl') &&
       (cs.position==='fixed' || cs.position==='absolute') &&
       (parseFloat(cs.marginTop)>0 || parseFloat(cs.marginLeft)>0)){
        out.push({sel,repair:{margin:'0px'}});
    }
    // Detect images placed at viewport coordinates inside an offset, clipping panel.
    // Keep intentional crops unless the measured target actually improves.
    if(el.matches('img[data-pf-role="texture"]') && cs.position==='absolute' &&
       el.offsetParent && cs.transform==='none' && r.width>=60 && r.height>=60){
       const p=el.offsetParent.getBoundingClientRect();
       const x=Math.round(parseFloat(cs.left)), y=Math.round(parseFloat(cs.top));
       if((p.left>8 || p.top>8) && x>=0 && y>=0 && x+r.width<=innerWidth+1 && y+r.height<=innerHeight+1 &&
          (r.bottom>p.bottom+5 || r.right>p.right+5 || r.bottom>innerHeight || r.right>innerWidth)){
           out.push({sel,repair:{position:'fixed',left:x+'px',top:y+'px'}});
       }
    }
    if(!el.children.length && el.textContent.trim() && el.textContent.length<=40 &&
       cs.whiteSpace==='nowrap' && r.width>=45 && el.scrollWidth>el.clientWidth+3 &&
       el.clientWidth>el.scrollWidth*.68 && parseFloat(cs.fontSize)>=13){
        const size=Math.floor(parseFloat(cs.fontSize)*el.clientWidth/el.scrollWidth);
        if(size>=11)out.push({sel,repair:{'font-size':size+'px'}});
    }
    if(!el.children.length && el.textContent.trim() && el.textContent.length<=24 &&
       cs.whiteSpace==='normal' && r.width>=25 && r.height<parseFloat(cs.fontSize)*1.9 &&
       el.scrollHeight>el.clientHeight+4 && el.scrollHeight>parseFloat(cs.fontSize)*1.7){
        const label=document.createRange();label.selectNodeContents(el);
        const lines=[...label.getClientRects()];
        if(lines.length>=2 && lines.reduce((sum,line)=>sum+line.width,0)<r.width*1.45)
            out.push({sel,repair:{'white-space':'nowrap','font-size':Math.max(11,Math.floor(parseFloat(cs.fontSize)*r.width/lines.reduce((sum,line)=>sum+line.width,0)))+'px'}});
    }
    if(r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth) continue;
    if(cs.translate!=='none'||cs.scale!=='none'||cs.transform!=='none'||cs.writingMode!=='horizontal-tb') continue;
    const isImg=el.tagName==='IMG';
    if(!isImg && (el.children.length || !el.textContent.trim() || el.textContent.length>60)) continue;
    if(isImg && !el.matches('[data-pf-role="texture"]')) continue;
    let t=r, ink=false;
    if(!isImg){
        const range=document.createRange();range.selectNodeContents(el);
        if(range.getClientRects().length!==1)continue;
        t=range.getBoundingClientRect();
        if(cs.font && cs.direction==='ltr' && cs.textTransform==='none' &&
           cs.letterSpacing==='normal' && cs.wordSpacing==='0px' && el.textContent===el.textContent.trim()){
            const ctx=document.createElement('canvas').getContext('2d');
            ctx.font=cs.font;
            const m=ctx.measureText(el.textContent);
            const w=m.actualBoundingBoxLeft+m.actualBoundingBoxRight;
            const h=m.actualBoundingBoxAscent+m.actualBoundingBoxDescent;
            if(Math.abs(m.width-t.width)<1 && w>0 && h>0 && Number.isFinite(m.fontBoundingBoxAscent)){
                const baseline=t.y+(t.height+m.fontBoundingBoxAscent-m.fontBoundingBoxDescent)/2;
                t=new DOMRect(t.x-m.actualBoundingBoxLeft,baseline-m.actualBoundingBoxAscent,w,h);
                ink=true;
            }
        }
    }
    // Only OCR-matched text may use the smaller ink height. Edge search
    // still needs the original minimum to avoid following unrelated detail.
    const minHeight = includeSmall && ink ? 7 : 11;
    if(t.width<22||t.height<minHeight||t.width>innerWidth*.55||t.height>innerHeight*.6)continue;
    out.push({sel, ink, opacity:+cs.opacity, img:isImg,normal:isImg && cs.mixBlendMode==='normal',fadeOK:isImg && cs.maskImage==='none' && cs.mixBlendMode==='normal',
        text:isImg?'':el.textContent.trim(),font:parseFloat(cs.fontSize),
        plain:!isImg && cs.display!=='inline' && !el.matches('input,select,button') &&
              cs.backgroundColor==='rgba(0, 0, 0, 0)' && cs.borderStyle==='none',
        box:[t.x,t.y,t.width,t.height].map(Math.round),
        offset:[t.x+t.width/2-r.x-r.width/2,t.y+t.height/2-r.y-r.height/2],
        scaleOK:!el.matches('input,select,button') && r.width<t.width*1.4 && r.height<t.height*1.6});
 }
 return out.slice(0,180);
}"""


def _edges(gray):
    # Preserve polarity to avoid correlating light glyphs with dark gaps.
    return cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32) - cv2.GaussianBlur(gray, (0, 0), 4)


def _align(ref, rendered, nodes):
    h, w = ref.shape
    target = _edges(ref)
    previous = _edges(rendered)
    changes = {}
    for node in nodes:
        if "box" not in node:
            continue
        x, y, bw, bh = node["box"]
        large = bw * bh > 48000
        tile = previous[y : y + bh, x : x + bw]
        if tile.size < 100 or tile.std() < 4:
            continue
        sx, sy = min(120, max(42, bw // 2)), min(70, max(32, bh))
        a, b = max(x - sx, 0), max(y - sy, 0)
        region = target[b : y + bh + sy, a : x + bw + sx]
        factor = 3 if large else 1
        if large:
            region = cv2.resize(region, None, fx=1 / 3, fy=1 / 3, interpolation=cv2.INTER_AREA)
        scales = (1.0, 0.95, 1.05, 0.9, 1.1, 0.85, 1.15) if node["img"] and node["scaleOK"] and not large else (1.0,)
        best = 0.48 if node["img"] else 0.45
        rule = {}
        for s in scales:
            tw, th = round(bw * s / factor), round(bh * s / factor)
            if tw > region.shape[1] or th > region.shape[0]:
                continue
            patch = cv2.resize(tile, (tw, th), interpolation=cv2.INTER_AREA)
            result = cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED)
            _, score, _, (mx, my) = cv2.minMaxLoc(result)
            dx = round(a + (mx + tw / 2) * factor - x - bw / 2)
            dy = round(b + (my + th / 2) * factor - y - bh / 2)
            score -= 0.001 * (abs(dx) + abs(dy)) + abs(s - 1) * 0.22
            if score <= best:
                continue
            best = score
            rule = {}
            if s != 1:
                rule["scale"] = str(s)
                dx -= round(node["offset"][0] * (s - 1))
                dy -= round(node["offset"][1] * (s - 1))
            if abs(dx) + abs(dy) >= (5 if large else 1):
                rule["translate"] = f"{dx}px {dy}px"
        if rule:
            changes[node["sel"]] = rule
    return changes


def _fades(ref, rendered, nodes):
    """Find images whose upper details agree but lower edge obscures the underlying panel."""
    changes = {}
    for node in nodes:
        if not node.get("fadeOK"):
            continue
        x, y, w, h = node["box"]
        if min(w, h) < 110 or max(w / h, h / w) > 2:
            continue
        expected = ref[y : y + h, x : x + w]
        actual = rendered[y : y + h, x : x + w]
        if actual.shape != (h, w):
            continue
        edge = _edges(actual)
        target = _edges(expected)
        # Never modify a good match or a wholly unrelated image.
        top = np.s_[h // 10 : h // 2]
        if edge[top].std() < 4 or target[top].std() < 4:
            continue
        corr = np.corrcoef(edge[top].ravel(), target[top].ravel())[0, 1]
        if corr < 0.56:
            continue
        for percent in (70, 60, 50):
            start = h * percent // 100
            roi = np.s_[start:, w // 5 : 4 * w // 5]
            if np.abs(expected[roi].astype(float) - actual[roi]).mean() < 12:
                continue
            if edge[roi].std() < 5 or edge[roi].std() < target[roi].std() * 1.5:
                continue
            changes[node["sel"]] = {
                "mask-image": f"linear-gradient(black {percent-5}%,transparent {min(100, percent+12)}%)"
            }
            break
    return changes


def _error_grids(ref, before, after):
    """Reject visible new errors even when the overall metric improves."""
    old = cv2.absdiff(ref, before)
    new = cv2.absdiff(ref, after)
    for size in ((12, 8), (24, 16)):
        prev = cv2.resize(old.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        cur = cv2.resize(new.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        yield size, cur - prev, np.maximum(4.0, prev * 0.35)


def _light_strength(ref, before, after):
    """Keep a margin for nonlinear alpha blending. Verify the retry in the browser."""
    return min(0.7, *(float(np.min(0.8 * limit / np.maximum(delta, 1.0)))
                      for _, delta, limit in _error_grids(ref, before, after)))


def _regressions(ref, before, after):
    """Reject visible new errors even when the overall metric improves."""
    for size, delta, limit in _error_grids(ref, before, after):
        for y, x in zip(*np.nonzero(delta > limit)):
            yield (
                x * ref.shape[1] / size[0],
                y * ref.shape[0] / size[1],
                (x + 1) * ref.shape[1] / size[0],
                (y + 1) * ref.shape[0] / size[1],
            )


def _local_guard(ref, before, after):
    return not any(_regressions(ref, before, after))


def _css(rules):
    return "\n".join(
        s + "{" + "".join(f"{k}:{v}!important;" for k, v in props.items()) + "}" for s, props in rules.items()
    )


async def align_layout(preview: str, ref_path: Path, width: int, height: int, lines=None, graph=None) -> str:
    """Restore offscreen content, then retain visual improvements."""
    async with _RENDER_SEMAPHORE, async_playwright() as pw:
        start = time.monotonic()
        browser = await pw.chromium.launch(
            executable_path=discover_chromium_executable(), args=["--disable-gpu", "--disable-dev-shm-usage"]
        )
        try:
            page = await browser.new_page(
                viewport={"width": width, "height": height}, java_script_enabled=False
            )
            await page.route("**/*", lambda route: route.abort())
            await page.set_content(preview, wait_until="load", timeout=12000)
            await page.evaluate("""async () => {
                await document.fonts.ready;
                const s=document.createElement("style");
                s.textContent="*{transition:none!important;animation:none!important}";
                document.head.appendChild(s);
                document.head.appendChild(document.createElement('style'));
            }""")
            # Chromium's fast PNG encoding avoids compression work on trial renders.
            cdp = await page.context.new_cdp_session(page)

            async def snapshot():
                import base64

                frame = await cdp.send("Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True})
                return base64.b64decode(frame["data"])

            ref_data = await asyncio.to_thread(_prep_reference_eval, ref_path, width, height)
            with Image.open(ref_path) as im:
                reference = np.array(im.convert("RGB").resize((width, height)))
                ref = cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY)
                if lines:
                    from app.rendering.card_geometry import _GEOMETRY, cards

                    targets = cards(reference, lines)
                else:
                    targets = []
            png = await snapshot()
            score = await asyncio.to_thread(_score_png_bytes, png, *ref_data)
            selected = ""
            lights = []
            for stage in (
                "anchors",
                "bounds",
                "offset",
                "repair",
                "blend",
                "group_blend",
                "group_lighten",
                "layer_pose",
                "focus",
                "cards",
                "layers",
                "text",
                "paragraphs",
                "align",
                "missing",
                "effects",
                "light",
                "panels",
                "fade",
            ):
                # Finish the current verified stylesheet before the caller's timeout.
                if time.monotonic() - start > (12.5 if stage == "effects" else 14):
                    break
                if stage in ("anchors", "text", "offset") and not lines or stage in ("cards", "layers", "missing") and not targets:
                    continue
                if stage == "layer_pose":
                    # The model has already rendered its page. Use only images on that page.
                    from app.rendering.rendered_layers import SAMPLES, proposals

                    samples = await page.evaluate(SAMPLES)
                    alternatives = await asyncio.to_thread(proposals, ref, samples)
                    for option in alternatives:
                        if time.monotonic() - start > 11:
                            break
                        candidate = selected + "\n" + _css(option)
                        await page.evaluate("css=>document.head.lastElementChild.textContent=css", candidate)
                        trial = await snapshot()
                        before = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
                        after = cv2.imdecode(np.frombuffer(trial, np.uint8), cv2.IMREAD_GRAYSCALE)
                        if _local_guard(ref, before, after):
                            value = await asyncio.to_thread(_score_png_bytes, trial, *ref_data)
                            if value > score + .05:
                                score, png, selected = value, trial, candidate
                        await page.evaluate("css=>document.head.lastElementChild.textContent=css", selected)
                    continue
                if stage in ("anchors", "cards", "offset", "layers", "missing", "light", "panels", "focus"):
                    nodes = []
                else:
                    nodes = await page.evaluate(_MEASURE, stage == "text")
                if stage == "anchors":
                    from app.rendering.anchor_fit import ANCHORS
                    rules = await page.evaluate(ANCHORS, lines)
                elif stage == "bounds":
                    from app.rendering.symbol_geometry import controls

                    rules = {n["sel"]: n["props"] for n in nodes if "props" in n}
                    out_of_view = len(rules)
                    rules.update(controls(ref, nodes, cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)))
                    from app.rendering.symbol_geometry import ornament

                    marker = (
                        ornament(
                            reference,
                            cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1],
                            lines,
                        )
                        if lines
                        else {}
                    )
                    if marker and await page.evaluate(
                        """props=>{
                        if([document.body,document.documentElement].some(el=>getComputedStyle(el).transform!=='none')||!['normal','none'].includes(getComputedStyle(document.body,'::before').content)) return false;
                        const x=parseInt(props.left),y=parseInt(props.top),w=parseInt(props.width),h=parseInt(props.height);
                        return ![...document.querySelectorAll("a,button,input,select,textarea,[role=button]")].some(el=>{
                            const r=el.getBoundingClientRect();
                            return r.left<x+w && r.right>x && r.top<y+h && r.bottom>y;
                        });
                    }""",
                        marker["body::before"],
                    ):
                        rules.update(marker)

                elif stage == "offset":
                    rules = await page.evaluate(_GEOMETRY, {"offsets": lines})
                elif stage == "missing":
                    from app.rendering.card_geometry import missing_faces

                    drawn = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
                    missing = missing_faces(reference, drawn, targets)
                    if not missing:
                        continue
                    rules = await page.evaluate(_GEOMETRY, {"missing": missing})
                elif stage == "layers":
                    from app.matching.layered_assets import face_composition

                    data = await page.evaluate(_GEOMETRY, {"layers": targets, "sample": True})
                    rules = data.get("rules", {})
                    for sel, props in face_composition(reference, data.get("samples", [])).items():
                        rules.setdefault(sel, {}).update(props)
                elif stage == "cards":
                    rules = await page.evaluate(_GEOMETRY, {stage: targets})
                elif stage == "effects":
                    if not lines or not any(n.get("normal") for n in nodes):
                        continue
                    from app.layers.layer_effects import effects

                    allow = await page.evaluate(
                        """()=>['none','normal'].includes(getComputedStyle(document.body,'::after').content)
                        && [document.body,document.documentElement].every(el=>getComputedStyle(el).transform==='none')"""
                    )
                    hide = {n["sel"]: {"visibility": "hidden"} for n in nodes if n.get("normal")}
                    try:
                        await page.evaluate(
                            "css=>document.head.lastElementChild.textContent=css",
                            selected + "\n" + _css(hide),
                        )
                        hidden = await snapshot()
                    finally:
                        await page.evaluate("css=>document.head.lastElementChild.textContent=css", selected)

                    def rgb(data):
                        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]

                    view, bg = rgb(png), rgb(hidden)
                    rules = await asyncio.to_thread(effects, reference, view, bg, nodes, lines, allow)
                    from app.rendering.ambient_light import light

                    for node in nodes:
                        if node.get("normal") and "box" in node and len(lights) < 2:
                            hint = light(reference, view, bg, node["box"])
                            if hint:
                                lights.append(hint)
                    overlay = rules.get("body::after")
                    if overlay and await page.evaluate(
                        """props=>{
                        const x=parseInt(props.left),y=parseInt(props.top),w=parseInt(props.width),h=parseInt(props.height);
                        return [...document.querySelectorAll('a,button,input,select,textarea,[role=button]')].some(el=>{
                            const r=el.getBoundingClientRect();
                            return r.left<x+w && r.right>x && r.top<y+h && r.bottom>y;
                        });
                    }""",
                        overlay,
                    ):
                        del rules["body::after"]
                elif stage == "light":
                    if not lights:
                        continue
                    from app.rendering.ambient_light import BACKGROUND

                    rules = await page.evaluate(BACKGROUND, lights)
                elif stage == "panels":
                    from app.rendering.panel_light import _PANELS, panel_rules

                    panels = await page.evaluate(_PANELS)
                    drawn = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
                    rules = await asyncio.to_thread(panel_rules, reference, drawn, panels)
                elif stage == "paragraphs":
                    if not lines:
                        continue
                    from app.rendering.paragraph_fit import MEASURE
                    rules = await page.evaluate(MEASURE,lines)
                elif stage == "text":
                    from app.rendering.text_geometry import text_rules

                    rules = text_rules(nodes, lines, width, height)
                elif stage == "focus":
                    from app.rendering.rendered_layers import _FOCUS_AREAS, focus_rules

                    areas = await page.evaluate(_FOCUS_AREAS)
                    rendered = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
                    rules = await asyncio.to_thread(focus_rules, ref, rendered, areas)
                elif stage == "group_lighten":
                    rules = {n["sel"]: {"mix-blend-mode": "lighten"} for n in nodes if "groupBlend" in n}
                elif stage == "group_blend":
                    rules = {n["sel"]: n["groupBlend"] for n in nodes if "groupBlend" in n}
                elif stage == "blend":
                    rules = {n["sel"]: n["blend"] for n in nodes if "blend" in n}
                elif stage == "repair":
                    rules = {n["sel"]: n["repair"] for n in nodes if "repair" in n}
                else:
                    rendered = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
                    rules = await asyncio.to_thread(
                        _align if stage == "align" else _fades, ref, rendered, nodes
                    )
                if not rules:
                    continue
                before = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
                # At most one retry excluding changes near a local regression.
                for attempt in range(2):
                    candidate = selected + "\n" + _css(rules)
                    await page.evaluate("css=>document.head.lastElementChild.textContent=css", candidate)
                    trial = await snapshot()
                    after = cv2.imdecode(np.frombuffer(trial, np.uint8), cv2.IMREAD_GRAYSCALE)
                    bad = list(_regressions(ref, before, after))
                    # Reinstating a missing control can increase local error on a
                    # previously empty patch. Require fewer offscreen nodes.
                    restored = False
                    if stage == "bounds":
                        remaining = await page.evaluate(_MEASURE)
                        restored = sum("props" in n for n in remaining) < out_of_view
                    if not bad or restored or stage in ("anchors", "repair", "offset", "cards"):
                        value = await asyncio.to_thread(_score_png_bytes, trial, *ref_data)
                        # An absent control can score better than a visible but
                        # misaligned one. Prioritize returning controls to the viewport
                        # while bounding the temporary loss before text alignment.
                        minimum = -1.0 if restored else (0.3 if bad else 0.05)
                        if (
                            stage in ("effects", "bounds", "focus", "group_blend", "group_lighten")
                            and not bad
                            and cv2.norm(ref, after, cv2.NORM_L1) < cv2.norm(ref, before, cv2.NORM_L1)
                        ):
                            minimum = 0 if stage == "bounds" else 0.005
                        if stage == "focus" and cv2.norm(ref, after, cv2.NORM_L1) >= cv2.norm(ref, before, cv2.NORM_L1):
                            break
                        if value > score + minimum:
                            score, png, selected = value, trial, candidate
                        break
                    if stage == "panels" and not attempt:
                        strength = _light_strength(ref, before, after)
                        rules = await asyncio.to_thread(panel_rules, reference, drawn, panels, strength)
                        continue
                    if attempt or stage not in ("align", "text"):
                        break
                    for node in nodes:
                        if node["sel"] in rules and "box" in node:
                            x, y, w, h = node["box"]
                            if any(
                                x - 120 < r and x + w + 120 > l and y - 70 < b and y + h + 70 > t
                                for l, t, r, b in bad
                            ):
                                del rules[node["sel"]]
                    if not rules:
                        break
                await page.evaluate("css=>document.head.lastElementChild.textContent=css", selected)
            from app.matching.composite_fit import fit
            from app.rendering.surface_fit import fit_surfaces
            from app.interaction.verify_effects import fit_effects
            from app.rendering.tone_fit import fit_tone
            from app.rendering.ink_fit import fit_ink
            await page.evaluate("css=>document.head.lastElementChild.textContent=css", selected)
            async def shared_layers(page,reference,snapshot,seconds):
                if graph is None:return ''
                from app.layers.layer_compiler import compile_graph
                out=await compile_graph(page,graph,reference,snapshot,seconds=seconds)
                if out:
                    await page.evaluate("c=>{let s=document.createElement('style');s.textContent=c;document.head.append(s)}",out)
                return out
            async def shared_edges(page,reference,snapshot,seconds):
                if graph is None:return ''
                from app.rendering.edge_review import inspect_edges
                out,checks=await inspect_edges(page,reference,snapshot,seconds)
                graph.events.append({'edges':checks})
                if out:
                    await page.evaluate("c=>{let s=document.createElement('style');s.textContent=c;document.head.append(s)}",out)
                return out
            for solver,budget in ((shared_edges,1.6),(shared_layers,6.),(fit_effects,2.),(fit_surfaces,2.),
                                  (fit,4.),(fit_ink,2.5),(fit_tone,1.8)):
                if time.monotonic()-start>29:
                    break
                before_count=await page.evaluate("()=>document.head.childElementCount")
                try:
                    extra=await solver(page,reference,snapshot,seconds=budget)
                    if extra:
                        check=await snapshot()
                        value=await asyncio.to_thread(_score_png_bytes,check,*ref_data)
                        if graph is not None and solver in (shared_edges,shared_layers):
                            graph.events[-1]['accepted_sheet']=bool(value>=score)
                        if value>=score:
                            score=value
                            selected+="\n/* "+solver.__name__+" */\n"+extra
                except Exception:
                    import logging
                    logging.getLogger(__name__).warning("Optional fitting unavailable",exc_info=True)
                finally:
                    # Keep a single verified stylesheet. No rejected probe may affect a later measurement.
                    await page.evaluate("""([count,css])=>{
                        while(document.head.childElementCount>count)document.head.lastElementChild.remove();
                        document.head.lastElementChild.textContent=css;
                    }""",[before_count,selected])
            return selected
        finally:
            await browser.close()
