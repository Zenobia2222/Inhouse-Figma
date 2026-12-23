"""Repair a viewport coordinate mistakenly reused inside an offset container."""

ANCHORS = r"""lines=>{
 const norm=s=>s.normalize('NFKC').replace(/[^\p{Letter}\p{Number}]/gu,'').toLowerCase();
 const nodes=[...document.querySelectorAll('body *')];
 if(nodes.length>1500||lines.length>600)return {};
 const longEnough=s=>s.length>=5 || (s.length>=4 && /^\p{Script=Han}+$/u.test(s));
 const rows=lines.map(([s,x,y,w,h])=>({s:norm(s),x,y,w,h})).filter(l=>longEnough(l.s) && l.h>=6);
 const sources=[];
 for(const e of nodes){
    if(!(e instanceof HTMLElement)||e.matches('script,style,noscript,template'))continue;
    // Inline emphasis divides one heading into several DOM text nodes.
    // Count that heading once and do not let nested spans vote twice.
    const kids=[...e.children];
    if(kids.length&&kids.every(k=>k.matches('em,strong,i,b,span,small,mark,u')&&
       getComputedStyle(k).display==='inline'&&getComputedStyle(k).position==='static')){
       const label=norm(e.textContent);
       if(longEnough(label)&&label.length<=1500&&getComputedStyle(e).visibility==='visible'
          &&rows.some(l=>label===l.s)){
          const range=document.createRange();range.selectNodeContents(e);
          const r=range.getBoundingClientRect();
          if(r.height>3&&r.width>3&&r.height<=parseFloat(getComputedStyle(e).fontSize)*2){
             sources.push({e,s:label,r,whole:true});
             continue;
          }
       }
    }
    if(sources.some(a=>a.whole&&a.e.contains(e)))continue;
    for(const n of e.childNodes){
       if(n.nodeType!==3)continue;
       const s=norm(n.nodeValue);
       if(!longEnough(s)||s.length>1500)continue;
       const range=document.createRange();range.selectNodeContents(n);
       const r=[...range.getClientRects()].find(a=>a.width>3&&a.height>3);
       if(!r||getComputedStyle(e).visibility!=='visible')continue;
       sources.push({e,s,r});
    }
 }
 const proposals=new Map();
 for(const l of rows){
    if(rows.some(other=>other!==l&&other.s===l.s))continue;
    const matches=sources.filter(a=>a.s.startsWith(l.s));
    if(matches.length!==1)continue;
    const {e,r}=matches[0];
    const dx=r.x-l.x,dy=r.y+r.height/2-l.y-l.h/2;
    const tol=Math.max(12,Math.min(l.h,32));
    if(Math.max(Math.abs(dx),Math.abs(dy))<45)continue;
    for(let a=e;a&&a!==document.body;a=a.parentElement){
        const s=getComputedStyle(a);
        if(s.transform!=='none'||s.translate!=='none'||s.scale!=='none')break;
        if(s.position!=='absolute'||!a.offsetParent)continue;
        const p=a.offsetParent.getBoundingClientRect(),box=a.getBoundingClientRect();
        const x=Math.abs(dx-p.x)<tol&&Math.abs(p.x)>Math.max(16,tol*.8)&&Number.isFinite(parseFloat(s.left));
        const y=Math.abs(dy-p.y)<tol&&Math.abs(p.y)>44&&Number.isFinite(parseFloat(s.top));
        if(!x&&!y||(!x&&Math.abs(dx)>Math.max(42,l.w*.21))||(!y&&Math.abs(dy)>tol*2))continue;
        const tx=box.x-(x?p.x:0),ty=box.y-(y?p.y:0);
        if(tx < -2||ty < -2||tx+box.width>innerWidth+2||ty+box.height>innerHeight+2||
           l.x+l.w/2<tx-16||l.x+l.w/2>tx+box.width+16||l.y<ty-tol||l.y>ty+box.height+tol)continue;
        if(!proposals.has(a))proposals.set(a,{count:0,votes:[],props:{}});
        const prop=proposals.get(a);
        prop.count++;prop.votes.push(e);
        if(x)prop.props.left=Math.round(parseFloat(s.left)-p.x)+'px';
        if(y)prop.props.top=Math.round(parseFloat(s.top)-p.y)+'px';
        break;
    }
 }
 const moved=[],rules={};
 for(const [a,{props,votes}] of [...proposals].sort(([a],[b])=>nodes.indexOf(a)-nodes.indexOf(b))){
    if(moved.some(m=>m.contains(a)))continue;
    // Moving an ancestor moves all its descendants. Require consensus.
    const descendants=sources.filter(t=>a.contains(t.e));
    if(descendants.length>1 && (votes.length<2||votes.length*2<descendants.length))continue;
    let path='',el=a;
    while(el&&el!==document.body&&el.parentElement){
       path='>:nth-child('+([].indexOf.call(el.parentElement.children,el)+1)+')'+path;
       el=el.parentElement;
    }
    if(!path||path.length>220||el!==document.body)continue;
    rules['body'+path]=props;
    moved.push(a);
 }
 return rules;
}"""
