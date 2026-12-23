"""Paired structural and interaction checks. No page-specific selectors or coordinates."""
from collections import Counter,defaultdict
import json, hashlib, math, re, time


def families(rows):
    # Sibling runs are prompts for the reviewer, never actions by themselves.
    parents=defaultdict(list)
    for row in rows:
        if row[4] and row[7] and not row[6] and min(row[5][2:])>=16:
            parents[row[1]].append(row)
    found=[]
    for siblings in parents.values():
        if len(siblings)>80:continue
        for axis in (0,1):
            ordered=sorted(siblings,key=lambda a:a[5][axis])
            for seed in ordered:
                box=seed[5]
                group=[]
                for r in ordered:
                    other=r[5]
                    if min(min(box[d],other[d])/max(box[d],other[d]) for d in (2,3))<.58:continue
                    cross=1-axis
                    if abs((box[cross]+box[cross+2]*.5)-(other[cross]+other[cross+2]*.5))>.45*max(box[cross+2],other[cross+2]):continue
                    if group and other[axis]<group[-1][5][axis]+group[-1][5][axis+2]*.72:continue
                    group.append(r)
                if len(group)<3 or len(group)>24:continue
                # Remove siblings belonging to another component family. Prefer a
                # repeated component name without its instance/variant suffix.
                def stem(r):
                    return re.split(r'[_/#（(\s]|[0-9]',r[3].strip(),maxsplit=1)[0]
                head,count=Counter(stem(r) for r in group).most_common(1)[0]
                if head and count>=3 and count>len(group)*.5:
                    group=[r for r in group if stem(r)==head]
                ids=[r[0] for r in group]
                if any(set(ids)<=set(g) for g in found):continue
                found=[g for g in found if not set(g)<set(ids)]
                found.append(ids)
                if len(found)>=10:return found
    return found


def feedback(groups,previous):
    msg=('\n按画面逐组判断候选，不能仅凭排列赋予点击。每组额外返回 groups 数组，'
         '各项为 {"index":从0开始的组序号,"role":"choice|display|other|uncertain","reason":"依据"}。'
         '有独立项目、同类标签、当前项与其他项状态明显不同，可标为 choice 并仅演示本地互斥选中。'
         '不要求提供隐藏页面。本地选中不应改变工作流、计时或业务数据。纯统计展示、图集、步骤进度、'
         '商品内容区不自动变成按钮。组内已有明确按钮时优先绑定真实按钮。'
         'choice 由平台按组成员自动生成本地选中，无需逐个输出。仍须给出 actions 和 unresolved。')
    if not groups:msg=''
    else:msg+='\n候选组 DOM 编号 '+json.dumps(groups)
    if previous:
        previous={k:v for k,v in previous.items() if k in ('verified_actions','failed','missed')}
        msg+='\n上轮验证，仅供比对。按本轮 DOM 重新定位，修复遗漏，保留有效操作。'+json.dumps(previous,ensure_ascii=False)[:1900]
    return msg


def variants(ids,lookup):
    """Only named sibling variants of the same component, each with its own text."""
    parsed=[re.split(r'[_/#（(]',lookup[i][3].strip(),maxsplit=1) for i in ids]
    return (len(ids)>=3 and all(len(p)==2 and p[0] and p[1] for p in parsed)
            and len({p[0] for p in parsed})==1 and len({p[1] for p in parsed})>1
            and all(lookup[i][4].strip() for i in ids))


def expand(plan,groups,rows,bound,demo=False):
    lookup={r[0]:r for r in rows}
    actions=list(plan['actions'])
    known=set(bound)|{a.get('id') for a in actions if isinstance(a,dict) and type(a.get('id'))==int}
    decisions={}
    choices=plan.get('groups',[])
    for item in choices if isinstance(choices,list) else []:
        if isinstance(item,dict) and type(item.get('index'))==int:decisions[item['index']]=item
    reviewed=[]
    def conflict(i):
        seen=set()
        while type(i)==int and i in lookup and i not in seen:
            if i in known:return True
            seen.add(i);i=lookup[i][1]
        return False
    for index,ids in enumerate(groups):
        item=decisions.get(index,{})
        reason=str(item.get('reason',''))[:160]
        role=item.get('role')
        if role not in ('display','choice','other','uncertain') or not reason.strip():role='uncertain'
        entry=dict(ids=ids,role=role,reason=reason,added=[])
        reviewed.append(entry)
        option=demo and variants(ids,lookup)
        entry['simulation_requested']=bool(option)
        if (role!='choice' and not option) or len(actions)+len(ids)>40:continue
        # A request for a whole group replaces overlapping speculative
        # single-item selections, never an explicit native action.
        def member(i):
            seen=set()
            while type(i)==int and i in lookup and i not in seen:
                if i in ids:return True
                seen.add(i); i=lookup[i][1]
            return False
        previous_actions=actions
        previous_known=known
        actions=[a for a in actions if not (isinstance(a,dict) and a.get('kind')=='select' and member(a.get('id')))]
        known=set(bound)|{a.get('id') for a in actions if isinstance(a,dict) and type(a.get('id'))==int}
        prior=set(known)
        if any(conflict(i) for i in ids):
            actions,known=previous_actions,previous_known
            continue
        known=set(ids)
        nested=any(conflict(i) for i in prior)
        known=prior
        if nested:
            actions,known=previous_actions,previous_known
            continue
        for pos,i in enumerate(ids,1):
            actions.append(dict(id=i,kind='select',group='local_option_'+str(index),
                                label=str(pos)+' · '+lookup[i][4][:48]))
            entry['added'].append(i)
        known.update(ids)
    return dict(plan,actions=actions),reviewed


def summary(r):
    return dict(status=r.get('status'),unchanged=r.get('initial_unchanged',False),
                bound=len(r.get('actions',[])),limited=len(r.get('limited',[])),
                verified_actions=[(x['kind'],x['label']) for x in r.get('actions',[])],
                missed=r.get('missing',[])[:10],groups=r.get('groups',[]),
                failed=[x['label'] for x in r.get('checks',[]) if not x['ok']])


def align_labels(plan,rows):
    """A unique exact visible caption outranks a conflicting model ordinal.
    Never infer a target, action kind or business result from the caption."""
    lookup={r[0]:r for r in rows}
    def clean(s):return re.sub(r"\s+","",str(s)).casefold()
    def ancestors(r):
        k=r[1]
        while k in lookup:
            yield k
            k=lookup[k][1]
    mapped=[];fixes=[]
    for a in plan['actions']:
        if not isinstance(a,dict) or type(a.get('id'))!=int or not a.get('label'):
            mapped.append(a);continue
        k=a['id'];label=clean(a['label'])
        current=lookup.get(k)
        if current and (label in clean(current[3]) or label in clean(current[4])):
            mapped.append(a);continue
        matches=[r for r in rows if clean(r[4])==label and r[4].strip()]
        outer=[r for r in matches if not set(ancestors(r)).intersection(m[0] for m in matches)]
        if len(outer)==1:
            fixes.append(dict(suggested=k,matched=outer[0][0],label=a['label'][:80]))
            a=dict(a,id=outer[0][0])
        mapped.append(a)
    return dict(plan,actions=mapped),fixes


def narrow(actions,rows,width,height):
    """Do not allow a proposed local button to claim a panel or the whole page."""
    lookup={r[0]:r for r in rows}
    out=[];rejected=[]
    for a in actions:
        if a['kind'] not in ('confirm','details','dismiss','select','toggle','remove'):
            out.append(a);continue
        r=lookup.get(a['id'])
        if not r:continue
        if not r[6] and (r[5][2]*r[5][3]>width*height*.25 or
                         (r[4] and a['label'] in r[4] and len(r[4])>3*len(a['label'])+10 and r[7]>1)):
            candidates=[t for t in rows if t[4].strip()==a['label'] and t[5][2]*t[5][3]<width*height*.25]
            valid=[]
            for c in candidates:
                k=c[1]
                while k in lookup and k!=r[0]:k=lookup[k][1]
                if k==r[0]:valid.append(c)
            if not valid:
                rejected.append(a['label']);continue
            a=dict(a,id=max(valid,key=lambda t:t[5][2]*t[5][3])[0])
        if any(t['id']==a['id'] for t in out):
            rejected.append(a['label']);continue
        out.append(a)
    return out,rejected


def retain(previous,actions,rows,keys,groups):
    # Only applies to an identical, immutable source tree. All actions are
    # re-exercised in the new browser after merging.
    lookup={r[0]:r for r in rows}
    def chain(i):
        seen=set()
        while i in lookup and i not in seen:
            seen.add(i); i=lookup[i][1]
        return seen
    def overlap(i,j):
        return i in chain(j) or j in chain(i)
    choice={v for g in groups if g.get('added') for v in g['ids']}
    result=[]
    for action in previous:
        i=action['id']
        if i not in lookup or not keys[i] or keys[i]!=action.get('source_key'):continue
        if action['kind']=='select' and choice & chain(i):continue
        result.append(action)
    for a in actions:
        if not any(overlap(a['id'],x['id']) for x in result):result.append(a)
    return result[:40]


def regressions(previous,now):
    """Match stable IDs first. If a rewrite removes IDs, use only unique labels."""
    from app.interaction.action_contract import evidence_level
    before,after=previous.get('actions',[]),now.get('actions',[])
    def key(x):return x.get('family_key') or x.get('source_key')
    def title(x):return (x['kind'],re.sub(r'\s+','',x['label']).casefold())
    captions = Counter(map(title, before)) | Counter(map(title, after))
    def contextual(actions, report):
        # Identical button captions are common. Pair them with named controls
        # attached to the very same list item, never by their screen order.
        result={}
        parents = report.get('native_parents', {})
        for a in actions:
            t=title(a)
            peers=()
            if a.get('target') is not None:
                peers=tuple(sorted(title(x) for x in actions if x is not a and x.get('owner')==a['target']))
            elif captions[t] > 1 and a.get('native_check') and not key(a):
                # Disambiguate repeated labels only with verified sibling controls.
                # Parent indexes are local to this render and never compared across rounds.
                parent = parents.get(str(a['id']))
                if parent is not None:
                    peers = tuple(sorted(
                        title(x) for x in actions if x is not a and x.get('native_check')
                        and parents.get(str(x['id'])) == parent and title(x) != t
                    ))
            result[id(a)]=(t,peers)
        return result
    old_ids,new_ids=contextual(before,previous),contextual(after,now)
    labels1,labels2=Counter(old_ids[id(x)] for x in before),Counter(new_ids[id(x)] for x in after)
    remaining=list(after)
    pairs=[];unknown=[];matched=[];reduced=[]
    for a in before:
        other=next((v for v in remaining if key(a) and key(a)==key(v) and a['kind']==v['kind']),None)
        if other:
            remaining.remove(other)
            pairs.append((a,other))
        else:unknown.append(a)
    lost=[]
    for a in unknown:
        other=None
        if labels1[old_ids[id(a)]]==labels2[old_ids[id(a)]]==1:
            other=next((v for v in remaining if old_ids[id(a)]==new_ids[id(v)] and (not key(v) or not key(a))),None)
        if other:
            remaining.remove(other)
            pairs.append((a,other))
            if key(a)!=key(other):matched.append(a['label'])
        else:lost.append((a['kind'],a['label']))
    for a,v in pairs:
        if (evidence_level(a)=='effect' and evidence_level(v)!='effect') or (a.get('target') is not None and v.get('target') is None):
            reduced.append((a['kind'],a['label']))
    return dict(missing=lost,reduced=reduced,matched_by_label=matched)


def lost(previous,now):
    change=regressions(previous,now)
    return change['missing']+change['reduced']


def source_repairs(scene):
    """Detect inferred clipping of overhanging transformed vectors, preserving real masks."""
    fixes={}
    for n,depth in scene.nodes:
        children=n.get('children',[])
        if not depth or n.get('mask') or any(k in n for k in ('clipsContent','clipContent','overflow')):continue
        if any(c.get('mask') for c in children):continue
        w=n['layoutStyle'].get('width',0);h=n['layoutStyle'].get('height',0)
        if not any(c.get('borderRadius') and c.get('fill') and abs(c['layoutStyle'].get('width',0)-w)<1
                   and abs(c['layoutStyle'].get('height',0)-h)<1 for c in children):continue
        for child in children:
            l=child['layoutStyle']
            if child.get('type')!='PATH' or any(l.get(k) for k in ('rotate','rotateX','rotateY','flipH','flipV')):continue
            if len(child.get('path',[]))!=1:continue
            raw=child['path'][0].get('transform','')
            if not isinstance(raw,str) or not re.fullmatch(r'matrix\([0-9eE.,+\s-]+\)',raw):continue
            try:a,b,c,d,tx,ty=map(float,re.split(r'[,\s]+',raw[7:-1].strip()))
            except ValueError:continue
            if not (abs(a-d)<.0001 and abs(b+c)<.0001 and abs(a*a+b*b-1)<.0001 and abs(b)>.0001):continue
            if l.get('width',0)<=w and l.get('height',0)<=h:continue
            fixes[n['id']]='overflow:visible;'
            # Transform the painted primitive only. Node boxes retain the source geometry.
            fixes[child['id']]=f'--source-paint-rotation:rotate({math.degrees(math.atan2(b,a)):.8f}deg);'
    return fixes


async def native_rounds(scene,dest,channel,report):
    from app.prototype import generate
    from app.layers.design_audit import inspect_source,MEASURE
    from app.visual_rsi import discover_chromium_executable,_RENDER_SEMAPHORE
    from playwright.async_api import async_playwright
    repairs=source_repairs(scene)
    original=json.loads((dest/'design-audit.json').read_text(encoding='utf8'))
    names={x['id']:x['name'] for x in scene.spec}
    best=None
    log=[]
    for idx in (1,2):
        started=time.monotonic()
        patch={} if idx==1 else repairs
        inline=scene.render(patch,inline=True)
        if idx==1:
            audit=original
            raw=(dest/'initial.png').read_bytes()
        else:
            async with _RENDER_SEMAPHORE, async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path=discover_chromium_executable(),args=['--disable-gpu'])
                try:
                    page=await browser.new_page(viewport=dict(width=scene.width,height=scene.height),
                                                java_script_enabled=False,offline=True,service_workers='block')
                    await page.set_content(inline,wait_until='load',timeout=30000)
                    await page.evaluate('async()=>{await document.fonts.ready}')
                    audit=inspect_source(scene,await page.evaluate(MEASURE))
                    raw=await page.screenshot(timeout=30000)
                finally:await browser.close()
        r=await generate(inline,scene.width,scene.height,channel,names,
                         joint={'previous':summary(best[1]) if best else {},'review_groups':idx>1,'demo_variants':bool(getattr(scene,'demo_variants',False)),
                                'keep':best[1]['actions'] if best else []})
        regression=lost(best[1],r) if best else []
        same=r.get('initial_unchanged',False)
        accepted=bool(same and not regression and len(audit['mismatches'])<=len(original['mismatches']))
        if best and len(r.get('limited',[]))>len(best[1].get('limited',[])) and len(r.get('actions',[]))<=len(best[1].get('actions',[])):
            accepted=False
        if best and not patch and len(r.get('actions',[]))==len(best[1].get('actions',[])) and not r.get('groups'):
            accepted=False
        if accepted:best=(idx,r,patch,audit,raw)
        log.append(dict(round=idx,accepted=accepted,lost=regression,interaction=summary(r),
                        issues=len(audit['mismatches']),manual=len(audit['manual_checks']),
                        changed_style_nodes=list(patch),elapsed=round(time.monotonic()-started,2)))
        (dest/f'joint-{idx}.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf8')
        (dest/f'joint-{idx}.png').write_bytes(raw)
        if not repairs and r.get('status')=='no_controls' and not r.get('families'):break
    report['variant_demo']=bool(getattr(scene,'demo_variants',False))
    report['joint_rounds']=log
    report['locked_reference']='MasterGo DSL'
    if not best:
        report['joint_selected']=None
        return dict(actions=[],model=channel[2],status='unverified',passed=False)
    idx,r,patch,audit,raw=best
    report['joint_selected']=idx
    report['design_audit']=dict(issues=len(audit['mismatches']),manual=len(audit['manual_checks']),
                                digest=audit['digest'],rendered=audit['rendered_count'])
    (dest/'design-audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf8')
    (dest/'index.html').write_text(scene.render(patch),encoding='utf8')
    (dest/'selected.png').write_bytes(raw)
    return r
