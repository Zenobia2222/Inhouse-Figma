"""Match an unbound, visible subregion of a transparent source before cropping."""
from __future__ import annotations

import re
import cv2
import numpy as np
from PIL import Image

from app.matching.source_match import unique_assets
from app.matching.sparse_pose import locate
from app.storage import get_nas_element_image_variant_path


def partial_bindings(ref,items,catalog):
    pending=[it for it in items if it.get('element_kind')=='texture'
             and not it.get('matched_element_id') and it.get('rect')
             and min(it['rect']['w'],it['rect']['h'])>=80]
    if not pending or ref.shape[0]*ref.shape[1]>5_000_000:
        return
    sparse=[]
    for el in list(unique_assets(catalog))[:48]:
        digest=el.get('image_hash')
        if (el.get('element_kind') not in ('texture',None) or el.get('file_ext')=='svg'
            or not re.fullmatch('[a-f0-9]{64}',digest or '')):
            continue
        try:
            with Image.open(get_nas_element_image_variant_path(digest,'original')) as image:
                if 'A' not in image.getbands() or min(image.size)<80 or image.width*image.height>18_000_000:
                    continue
                image.thumbnail((640,640))
                data=np.asarray(image.convert('RGBA'))
        except (OSError,ValueError,Image.DecompressionBombError):
            continue
        a=data[:,:,3]
        if not .012<a.mean()/255<.36 or (a>234).mean()>.16:
            continue
        sparse.append((el,data))
        # Partial comparisons are ambiguous in a large set of similar decorations.
        if len(sparse)>8:
            return
    if not sparse:
        return
    for item in pending[:max(1,12//len(sparse))]:
        r=item['rect']
        scores=[]
        for el,data in sparse:
            try:
                hits=locate(data,r,ref)
            except (ValueError,cv2.error):
                continue
            if hits:
                scores.append((hits[0],el))
        if not scores:
            continue
        scores.sort(key=lambda pair:pair[0][0],reverse=True)
        (quality,x,y,sw,sh),el=scores[0]
        if quality<.46 or len(scores)>1 and quality-scores[1][0][0]<.085:
            continue
        if sw<1.35*r['w'] or sh<1.18*r['h'] or max(sw,sh)>2.25*max(ref.shape):
            continue
        # Store the visible rectangle in the canvas. Oversized source coordinates
        # are relative to its clipping window, and never replace the visible box.
        note=(f"共享原图仅有局部可见。画布框是裁切窗口，保持其原坐标和大小，overflow:hidden。"
              f"窗口内原图用绝对定位 left:{round(x)}px;top:{round(y)}px;width:{round(sw)}px;"
              f"height:{round(sh)}px; 保持上层控件与文字。窗口依原稿用渐变蒙版柔化边缘。"
              "不要再将整幅原图压进这个窗口。")
        item.update(matched_element_id=el['id'],matched_element_kind='texture',
                    match_confidence='high',match_reason='透明素材局部纹理经多尺度定位，与其他候选差异明确',
                    effect_desc=(note+str(item.get('effect_desc') or ''))[:560])
