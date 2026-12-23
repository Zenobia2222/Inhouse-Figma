"""Re-review a bounded MasterGo refinement through the configured visual gateway."""
import asyncio
from pathlib import Path
import numpy as np
import cv2

from app.visual_rsi import (candidate_rank_key, compute_pixel_fidelity,
    render_html_to_png_and_metrics, run_visual_critic)
from app.matching.composite_fit import loss,improved


def _read(path):
    return cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),cv2.IMREAD_COLOR)


def local_gain(ref,old,new):
    target=_read(ref)
    before,after=_read(old),_read(new)
    if before is None or after is None or before.shape!=target.shape or before.shape!=after.shape:
        return False
    return bool(improved(loss(target,before),loss(target,after)))


async def review(scene,dest,ref,channel,report):
    from app.layers.layer_review import propose,proposal
    gateway,key,model,protocol=channel
    w,h=scene.width,scene.height
    report['rounds']=[]
    report['passed_target']=False
    report['model_id']=model
    best=None
    base=dict(report['selected'])
    measurements={}
    async def render(css,file):
        measurements[file]=[]
        return await render_html_to_png_and_metrics(scene.render(css,inline=True),dest/file,
            viewport_w=w,viewport_h=h,layer_measurement=(scene.graph,measurements[file]))
    async def evaluate(css,idx,audit,path):
        nonlocal best
        png=dest/path
        diff=dest/f'diff_r{idx}.png'
        pixel=await asyncio.to_thread(compute_pixel_fidelity,ref,png,diff,viewport_w=w,viewport_h=h)
        if not pixel.available:
            report['rounds'].append(dict(round=idx,error='pixel'))
            return
        crit=await run_visual_critic(reference_png=ref,rendered_png=png,audit=audit,pixel=pixel,
            gateway_base_url=gateway,api_key=key,model_id=model,protocol=protocol,diff_png=diff)
        rank=candidate_rank_key(validation_ok=True,audit=audit,pixel=pixel,critique=crit,round_idx=idx)
        row=dict(round=idx,pixel=pixel.pixel_score,audit=audit.to_dict(),review=crit.to_dict(),
                 rank=rank,render=path,available=crit.available)
        report['rounds'].append(row)
        if not crit.available or not audit.hard_constraints_ok:
            return
        if pixel.pixel_score+.001 < report['before']:
            row['rejected']='worse_than_source'
            return
        if best is not None and (rank<=best or pixel.pixel_score+.001<report['after']):
            row['rejected']='rollback'
            return
        scene.graph.measured=measurements.get(path,[])
        best=rank
        report.update(selected_round=idx,overall=crit.overall_score,verified=True,after=pixel.pixel_score,
                      passed_target=bool(crit.converged),audit=audit.to_dict(),review=crit.to_dict())
        report['selected'].update(css)
        (dest/'index.html').write_text(scene.render(css),encoding='utf8')
        (dest/'selected.png').write_bytes(png.read_bytes())
        if diff.exists():
            (dest/'diff.png').write_bytes(diff.read_bytes())
    first=await render(base,'audit.png')
    if not first.available:
        report['rounds'].append(dict(round=1,error='render'))
        return
    await evaluate(base,1,first,'audit.png')
    if not best or report.get('passed_target'):
        return
    try:
        plan=await propose(scene,channel,(dest/'audit.png').read_bytes(),ref,feedback=report['review'])
        report['refinement']=plan
        choices=[]
        for step in plan['changes']:
            layer=scene.plans.get(step['id'])
            if layer is None:
                continue
            rule=proposal(layer,step['op'],step['value'])
            if rule and rule not in base.get(layer['id'],''):
                choices.append((layer['id'],rule))
        if not choices:
            report['rounds'].append(dict(round=2,skipped='no_supported_changes'))
            return
        current=dict(base)
        prior=dest/'audit.png'
        kept=0
        # Each browser test changes only the addressed layer. Keep sibling ordering.
        for i,(uid,rule) in enumerate(choices[:6]):
            trial=dict(current)
            trial[uid]=trial.get(uid,'')+rule
            path=f'probe_{i}.png'
            audit=await render(trial,path)
            ok=audit.hard_constraints_ok and await asyncio.to_thread(local_gain,ref,prior,dest/path)
            report['trials'].append(dict(id=uid,css=rule,origin='second_plan',kept=bool(ok)))
            if ok:
                current,prior=trial,dest/path
                kept+=1
        if not kept:
            report['rounds'].append(dict(round=2,skipped='no_measured_gain'))
            return
        audit=await render(current,'audit_r2.png')
        if audit.available:
            await evaluate(current,2,audit,'audit_r2.png')
        else:
            report['rounds'].append(dict(round=2,error='render'))
    except Exception as exc:
        report['refinement_error']=type(exc).__name__
    finally:
        for file in dest.glob('probe_*.png'):
            file.unlink(missing_ok=True)
