"""Restore wrapping by measuring the actual fallback font at the browser."""
MEASURE=r"""lines=>{
 const norm=s=>s.normalize("NFKC").replace(/[^\p{Letter}\p{Number}]/gu,"").toLowerCase();
 const ctx=document.createElement('canvas').getContext('2d');
 const candidates=[];
 const source=lines.filter(l=>norm(l[0]).length>=4);
 for(const e of document.querySelectorAll('p,h1,h2,h3,h4,div,span,li')){
  if(candidates.length>=14)break;
  if([...e.children].some(c=>c.tagName!=='BR'))continue;
  const s=getComputedStyle(e), r=e.getBoundingClientRect(), f=parseFloat(s.fontSize);
  const text=norm(e.textContent);
  if(text.length<12||!f||s.transform!=='none'||s.position!=='absolute'||
     r.width<65||s.display==='none'||r.width>innerWidth*.85||s.translate!=='none')continue;
  const options=source.filter(l=>Math.abs(l[1]-r.x)<Math.max(46,.26*r.width) &&
                       Math.abs(l[2]-r.y)<Math.max(100,r.height*1.4)).sort((a,b)=>a[2]-b[2]);
  let rest=text, rows=[];
  for(const l of options){
    const t=norm(l[0]);if(!rest.startsWith(t))continue;
    if(rows.length && (l[2]-rows.at(-1)[2]<.52*f||l[2]-rows.at(-1)[2]>2.1*f))continue;
    rows.push(l);rest=rest.slice(t.length);if(!rest)break;
  }
  if(rest||rows.length<2||rows.length>7)continue;
  ctx.font=s.font;
  const ratios=rows.map(l=>l[3]/ctx.measureText(l[0]).width).sort((a,b)=>a-b);
  const scale=ratios[Math.floor((ratios.length-1)/2)];
  const line=(rows.at(-1)[2]-rows[0][2])/(rows.length-1);
  if(!(scale>=.70&&scale<=1.29&&line>=.88*f*scale&&line<=2.3*f*scale))continue;
  const width=Math.max(...rows.map(l=>l[3]))+Math.max(4,f*.18);
  const left=Math.min(...rows.map(l=>l[1])), top=rows[0][2]+(rows[0][4]-line)/2;
  if(Math.abs(top-r.y)>85||width>r.width*1.32||width<r.width*.64)continue;
  let n=e,sel='';
  while(n&&n!==document.body&&n.parentElement){
    sel='>:nth-child('+([].indexOf.call(n.parentElement.children,n)+1)+')'+sel;
    n=n.parentElement;
  }
  if(!sel||n!==document.body)continue;
  candidates.push(['body'+sel,{'font-size':(f*scale).toFixed(2)+'px','line-height':line.toFixed(2)+'px',
     width:Math.ceil(width)+'px',height:'auto','white-space':'normal',
     translate:Math.round(left-r.x)+'px '+Math.round(top-r.y)+'px'}]);
 }
 return Object.fromEntries(candidates)
}"""
