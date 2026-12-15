/**
 * Route-B Visual Edit Iframe Probe (`postMessage` bridge).
 * Supports Figma/PPT-grade component-level editing & AI target selection:
 *  - Overrides `pointer-events: none` while Visual Edit mode is active so decorative
 *    mascots/images/overlays are always selectable.
 *  - Dynamically hydrates JS-rendered DOM nodes (cards, list items, steps, buttons, images)
 *    with deterministic `data-pf-id="pf_dyn_N"` + MutationObserver so JS-generated components
 *    are just as selectable/draggable as static HTML nodes.
 *  - Component-unit snapping: prefers `[data-pf-component]` semantic units, seamlessly falls back
 *    to JS-rendered card/button/image units when an item wasn't explicitly tagged, and supports
 *    Alt+Click drill-down.
 *  - Single select, Ctrl/Cmd/Shift+Click multi-select, PPT-style marquee box select, & group drag.
 *  - Bidirectional sync with parent Chat Composer target chips (`ve_deselect_id` / `ve_clear_selection`).
 */
export function buildVisualEditProbeScript(channel: string): string {
  return `<script id="pf-visual-edit-probe">(function(){
var CH = ${JSON.stringify(channel)};
var active = false;
var toolMode = 'select'; // 'select' | 'marquee'
var selectedEls = [];
var hoveredEl = null;
var patches = {}; // pf_id -> { pf_id, component_name, dx, dy, width, height, text, reorder_delta }
var dragMode = null; // 'move' | 'resize-e' | 'resize-s' | 'resize-se' | 'marquee'
var dragMoved = false;
var startX = 0, startY = 0, baseW = 0, baseH = 0;
var groupBase = []; // [{ el, pfId, compName, dx, dy }]
var marqueeAdditive = false;
var dynCounter = 0;
var observer = null;

function post(type, payload){
  try { parent.postMessage(Object.assign({ channel: CH, type: type }, payload || {}), '*'); } catch(_) {}
}

// Active-mode style: unlock pointer-events ONLY on explicit components & media (never blanket [data-pf-id]
// which could re-enable invisible decorative glow overlays), and disable native browser image ghost-dragging.
var activeStyleEl = document.createElement('style');
activeStyleEl.id = '__pf_ve_active_style__';
activeStyleEl.textContent = '[data-pf-component], img, button, a, canvas { pointer-events: auto !important; } img { -webkit-user-drag: none !important; user-select: none !important; }';

var uiRoot = document.createElement('div');
uiRoot.id = '__pf_ve_root__';
uiRoot.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483640;display:none;';

var hoverBox = document.createElement('div');
hoverBox.style.cssText = 'position:fixed;border:1.5px dashed #0d99ff;background:rgba(13,153,255,0.06);pointer-events:none;display:none;border-radius:4px;box-sizing:border-box;';
var hoverBadge = document.createElement('div');
hoverBadge.style.cssText = 'position:absolute;top:-20px;left:-1px;background:rgba(13,153,255,0.92);color:#fff;font:600 10px/16px system-ui,-apple-system,sans-serif;padding:1px 6px;border-radius:3px;white-space:nowrap;';
hoverBox.appendChild(hoverBadge);

var marqueeBox = document.createElement('div');
marqueeBox.style.cssText = 'position:fixed;border:1.5px solid #0d99ff;background:rgba(13,153,255,0.14);pointer-events:none;display:none;border-radius:2px;box-sizing:border-box;';

var selContainer = document.createElement('div');
selContainer.style.cssText = 'position:fixed;inset:0;pointer-events:none;';

var resizeLayer = document.createElement('div');
resizeLayer.style.cssText = 'position:fixed;pointer-events:none;display:none;box-sizing:border-box;';
function makeHandle(cursor, posCss, mode){
  var h = document.createElement('div');
  h.style.cssText = 'position:absolute;width:9px;height:9px;background:#fff;border:2px solid #0d99ff;border-radius:2px;pointer-events:auto;cursor:' + cursor + ';' + posCss;
  h.addEventListener('mousedown', function(e){
    if(!active || selectedEls.length !== 1) return;
    e.preventDefault(); e.stopPropagation();
    startResize(mode, e);
  });
  return h;
}
resizeLayer.appendChild(makeHandle('ew-resize', 'right:-5px;top:50%;transform:translateY(-50%);', 'resize-e'));
resizeLayer.appendChild(makeHandle('ns-resize', 'bottom:-5px;left:50%;transform:translateX(-50%);', 'resize-s'));
resizeLayer.appendChild(makeHandle('nwse-resize', 'right:-5px;bottom:-5px;', 'resize-se'));

uiRoot.appendChild(hoverBox);
uiRoot.appendChild(selContainer);
uiRoot.appendChild(resizeLayer);
uiRoot.appendChild(marqueeBox);

function ensureMounted(){
  if(document.body && !document.getElementById('__pf_ve_root__')){
    document.body.appendChild(uiRoot);
  }
}

function setActiveStyle(on){
  if(on){
    if(document.head && !document.getElementById('__pf_ve_active_style__')){
      document.head.appendChild(activeStyleEl);
    }
  } else {
    var ex = document.getElementById('__pf_ve_active_style__');
    if(ex && ex.parentNode) ex.parentNode.removeChild(ex);
  }
}

function isInsideOverlay(el){
  return !!(el && el.closest && el.closest('#__pf_ve_root__'));
}

/**
 * Hydrate any dynamically JS-rendered DOM elements (repeating cards/steps/rows, buttons,
 * images, or elements carrying data-pf-component) with runtime data-pf-id="pf_dyn_N"
 * so they are first-class selectable/draggable/marquee-selectable units.
 */
function hydrateDynamicComponents(){
  if(!document.body) return;
  var selector = '[data-pf-component], button, a, img, canvas, li, tr, article, section, [role="button"], [role="tab"], [role="listitem"], [class*="card"], [class*="item"], [class*="step"], [class*="protocol"], [class*="btn"], [class*="pill"], [class*="badge"], [class*="chip"], [class*="tile"], [class*="panel"], [class*="widget"]';
  var nodes = document.querySelectorAll(selector);
  for(var i = 0; i < nodes.length; i++){
    var el = nodes[i];
    if(isInsideOverlay(el)) continue;
    if(!el.getAttribute('data-pf-id')){
      dynCounter += 1;
      el.setAttribute('data-pf-id', 'pf_dyn_' + dynCounter);
    }
  }
  // Also tag direct visual children of Flex/Grid containers that have >= 2 visible siblings
  // (catches generic JS-rendered lists/steps even if they use arbitrary class names)
  var containers = document.querySelectorAll('div, ul, ol, nav, footer, header, main');
  for(var j = 0; j < containers.length; j++){
    var parent = containers[j];
    if(isInsideOverlay(parent)) continue;
    if(parent.children.length < 2 || parent.children.length > 60) continue;
    var cs = window.getComputedStyle(parent);
    if(cs.display !== 'flex' && cs.display !== 'inline-flex' && cs.display !== 'grid' && cs.display !== 'inline-grid') continue;
    for(var k = 0; k < parent.children.length; k++){
      var ch = parent.children[k];
      if(isInsideOverlay(ch) || ch.tagName === 'SCRIPT' || ch.tagName === 'STYLE') continue;
      if(!ch.getAttribute('data-pf-id')){
        var cr = ch.getBoundingClientRect();
        if(cr.width >= 16 && cr.height >= 14){
          dynCounter += 1;
          ch.setAttribute('data-pf-id', 'pf_dyn_' + dynCounter);
        }
      }
    }
  }
}

function startObserver(){
  if(observer || !document.body || typeof MutationObserver === 'undefined') return;
  var timer = null;
  observer = new MutationObserver(function(){
    if(!active) return;
    if(timer) clearTimeout(timer);
    timer = setTimeout(function(){ hydrateDynamicComponents(); syncSelectionBoxes(); }, 120);
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

function getComponentLabel(el){
  if(!el) return '';
  var comp = el.getAttribute && el.getAttribute('data-pf-component');
  if(comp && comp.trim()) return comp.trim();
  var aria = el.getAttribute && el.getAttribute('aria-label');
  if(aria && aria.trim()) return aria.trim().slice(0, 28);
  var alt = el.getAttribute && el.getAttribute('alt');
  if(alt && alt.trim()) return alt.trim().slice(0, 28);
  var title = el.getAttribute && el.getAttribute('title');
  if(title && title.trim()) return title.trim().slice(0, 28);
  var txt = (el.textContent || '').replace(/\\s+/g, ' ').trim();
  if(txt && txt.length <= 24) return txt;
  if(txt) return txt.slice(0, 20) + '…';
  var pfId = (el.getAttribute && el.getAttribute('data-pf-id')) || '';
  return el.tagName.toLowerCase() + (pfId ? ' #' + pfId : '');
}

function getViewportRatio(el){
  if(!el || !el.getBoundingClientRect) return 0;
  var r = el.getBoundingClientRect();
  var vw = Math.max(1, window.innerWidth);
  var vh = Math.max(1, window.innerHeight);
  return (r.width * r.height) / (vw * vh);
}

function isPageBackground(el){
  if(!el || el === document.body || el === document.documentElement) return true;
  if(el.id === '__pf_ve_root__') return true;
  if(el.getAttribute && el.getAttribute('data-pf-component')) return false;
  var r = el.getBoundingClientRect();
  var vw = Math.max(1, window.innerWidth);
  var vh = Math.max(1, window.innerHeight);
  return (r.width >= vw * 0.90 && r.height >= vh * 0.80);
}

function isRepeatingCardLike(el){
  if(!el || !el.parentElement) return false;
  var tag = el.tagName.toLowerCase();
  if(tag === 'button' || tag === 'img' || tag === 'a' || tag === 'li' || tag === 'canvas') return true;
  var cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
  if(/(card|protocol|step|item|pill|badge|btn|chip|tile|tab|row)/.test(cls)) return true;
  return false;
}

function getEditableTarget(node, drillDown){
  var cur = node;
  var firstPf = null;
  var firstComp = null;
  var firstCard = null;
  while(cur && cur !== document.body && cur !== document.documentElement){
    if(cur.id === '__pf_ve_root__') return null;
    if(cur.getAttribute){
      var hasId = !!cur.getAttribute('data-pf-id');
      var hasComp = !!cur.getAttribute('data-pf-component');
      if(!firstPf && hasId) firstPf = cur;
      if(!firstCard && hasId && isRepeatingCardLike(cur) && getViewportRatio(cur) < 0.45){
        firstCard = cur;
      }
      if(!firstComp && hasComp && hasId){
        firstComp = cur;
      }
    }
    cur = cur.parentElement;
  }
  if(drillDown) return firstPf || firstComp;
  // Prefer explicit data-pf-component, UNLESS the user clicked a smaller interactive card/button
  // nested inside a large container panel (e.g. a card or button inside a modal/dock)
  if(firstComp && firstCard && firstComp.contains(firstCard) && firstComp !== firstCard && getViewportRatio(firstComp) > 0.25){
    return firstCard;
  }
  if(firstComp) return firstComp;
  if(firstCard) return firstCard;
  if(firstPf && !isPageBackground(firstPf)) return firstPf;
  return null;
}

function getPatch(pfId, el){
  if(!patches[pfId]) patches[pfId] = { pf_id: pfId };
  if(el){
    var cn = el.getAttribute('data-pf-component');
    if(cn) patches[pfId].component_name = cn;
  }
  return patches[pfId];
}

function readExistingTranslate(el){
  var pfId = el.getAttribute('data-pf-id');
  if(patches[pfId] && (patches[pfId].dx !== undefined || patches[pfId].dy !== undefined)){
    return { dx: patches[pfId].dx || 0, dy: patches[pfId].dy || 0 };
  }
  var cs = window.getComputedStyle(el).transform;
  if(cs && cs !== 'none'){
    var m = cs.match(/matrix\\(([^)]+)\\)/);
    if(m){
      var parts = m[1].split(',').map(Number);
      if(parts.length >= 6) return { dx: Math.round(parts[4] || 0), dy: Math.round(parts[5] || 0) };
    }
  }
  return { dx: 0, dy: 0 };
}

function syncHoverBox(el){
  if(!el || !active || selectedEls.indexOf(el) !== -1){
    hoverBox.style.display = 'none';
    return;
  }
  var r = el.getBoundingClientRect();
  hoverBox.style.display = 'block';
  hoverBox.style.left = r.left + 'px';
  hoverBox.style.top = r.top + 'px';
  hoverBox.style.width = Math.max(4, r.width) + 'px';
  hoverBox.style.height = Math.max(4, r.height) + 'px';
  hoverBadge.textContent = getComponentLabel(el) + ' · ' + Math.round(r.width) + '×' + Math.round(r.height);
}

function syncSelectionBoxes(){
  selContainer.innerHTML = '';
  if(!active || selectedEls.length === 0){
    resizeLayer.style.display = 'none';
    return;
  }
  selectedEls.forEach(function(el, i){
    if(!document.body.contains(el)) return;
    var r = el.getBoundingClientRect();
    var box = document.createElement('div');
    box.style.cssText = 'position:fixed;border:2px solid #0d99ff;background:rgba(13,153,255,0.06);pointer-events:none;border-radius:4px;box-sizing:border-box;left:' + r.left + 'px;top:' + r.top + 'px;width:' + Math.max(4, r.width) + 'px;height:' + Math.max(4, r.height) + 'px;';
    var b = document.createElement('div');
    var pfId = el.getAttribute('data-pf-id') || '';
    var p = patches[pfId] || {};
    var delta = (p.dx || p.dy) ? (' · Δ(' + (p.dx||0) + ',' + (p.dy||0) + ')') : '';
    var prefix = selectedEls.length > 1 ? ((i + 1) + '. ') : '';
    b.style.cssText = 'position:absolute;top:-22px;left:-2px;background:#0d99ff;color:#fff;font:600 10px/16px system-ui,-apple-system,sans-serif;padding:1px 6px;border-radius:3px;white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,0.25);';
    b.textContent = prefix + getComponentLabel(el) + ' · ' + Math.round(r.width) + '×' + Math.round(r.height) + delta;
    box.appendChild(b);
    selContainer.appendChild(box);
  });

  if(selectedEls.length === 1){
    var r1 = selectedEls[0].getBoundingClientRect();
    resizeLayer.style.display = 'block';
    resizeLayer.style.left = r1.left + 'px';
    resizeLayer.style.top = r1.top + 'px';
    resizeLayer.style.width = Math.max(4, r1.width) + 'px';
    resizeLayer.style.height = Math.max(4, r1.height) + 'px';
  } else {
    resizeLayer.style.display = 'none';
  }
}

function serializeEl(el){
  var pfId = el.getAttribute('data-pf-id') || '';
  var r = el.getBoundingClientRect();
  var parent = el.parentElement;
  var siblings = parent ? Array.prototype.slice.call(parent.children).filter(function(c){ return c.id !== '__pf_ve_root__'; }) : [];
  var idx = siblings.indexOf(el);
  var outer = '';
  try { outer = (el.outerHTML || '').slice(0, 12000); } catch(_) {}
  return {
    pf_id: pfId,
    component_name: getComponentLabel(el),
    tag: el.tagName.toLowerCase(),
    width: Math.round(r.width),
    height: Math.round(r.height),
    x: Math.round(r.left),
    y: Math.round(r.top),
    dx: (patches[pfId] && patches[pfId].dx) || 0,
    dy: (patches[pfId] && patches[pfId].dy) || 0,
    canMovePrev: idx > 0,
    canMoveNext: idx >= 0 && idx < siblings.length - 1,
    textPreview: (el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60),
    outer_html: outer,
    data_action: el.getAttribute('data-action') || ''
  };
}

function emitSelection(){
  selectedEls = selectedEls.filter(function(el){ return document.body.contains(el); });
  var list = selectedEls.map(serializeEl);
  var primary = list.length > 0 ? list[list.length - 1] : null;
  post('ve_select', {
    selected: primary,
    selectedList: list,
    patches: Object.values(patches),
    patchCount: Object.keys(patches).length
  });
}

function startMove(e){
  dragMode = 'move';
  dragMoved = false;
  startX = e.clientX;
  startY = e.clientY;
  groupBase = selectedEls.map(function(el){
    var tr = readExistingTranslate(el);
    return { el: el, pfId: el.getAttribute('data-pf-id'), dx: tr.dx, dy: tr.dy };
  });
}

function startResize(mode, e){
  if(selectedEls.length !== 1) return;
  dragMode = mode;
  dragMoved = false;
  startX = e.clientX;
  startY = e.clientY;
  var r = selectedEls[0].getBoundingClientRect();
  baseW = Math.round(r.width);
  baseH = Math.round(r.height);
}

function startMarquee(e, additive){
  dragMode = 'marquee';
  dragMoved = false;
  marqueeAdditive = !!additive;
  startX = e.clientX;
  startY = e.clientY;
  marqueeBox.style.left = startX + 'px';
  marqueeBox.style.top = startY + 'px';
  marqueeBox.style.width = '0px';
  marqueeBox.style.height = '0px';
  marqueeBox.style.display = 'block';
  hoverBox.style.display = 'none';
}

function rectsIntersect(a, b){
  return !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
}

/**
 * Unified PPT marquee hit-tester:
 * Combines explicit [data-pf-component] units AND dynamically rendered cards/buttons/images
 * so untagged JS-rendered items (like bottom step cards or rows) are NEVER invisible!
 */
function collectMarqueeHits(mRect){
  hydrateDynamicComponents();
  var allNodes = Array.prototype.slice.call(document.querySelectorAll('[data-pf-id]'));
  var hits = [];
  allNodes.forEach(function(el){
    if(isInsideOverlay(el) || isPageBackground(el)) return;
    var cs = window.getComputedStyle(el);
    if(cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return;
    var r = el.getBoundingClientRect();
    if(r.width < 8 || r.height < 8) return;

    var hasComp = !!el.getAttribute('data-pf-component');
    var cardLike = isRepeatingCardLike(el);
    if(!hasComp && !cardLike) return;

    // Skip huge container wrappers unless the marquee covers >= 65% of their area
    var ratio = getViewportRatio(el);
    if(ratio > 0.35){
      var coverW = Math.min(r.right, mRect.right) - Math.max(r.left, mRect.left);
      var coverH = Math.min(r.bottom, mRect.bottom) - Math.max(r.top, mRect.top);
      if(coverW <= 0 || coverH <= 0 || (coverW * coverH) / Math.max(1, r.width * r.height) < 0.65) return;
    }
    if(rectsIntersect(r, mRect)) hits.push(el);
  });

  // Prune ancestors when one or more descendants are already matched,
  // EXCEPT keep an explicit [data-pf-component] unit intact over its internal child tags (like <span>/<img> inside a button)
  return hits.filter(function(el){
    var elIsComp = !!el.getAttribute('data-pf-component');
    return !hits.some(function(other){
      if(other === el || !el.contains(other)) return false;
      var otherIsComp = !!other.getAttribute('data-pf-component');
      // If el is a small explicit component and other is just an untagged inner child, keep el (drop other below)
      if(elIsComp && !otherIsComp && getViewportRatio(el) < 0.25) return false;
      return true;
    });
  }).filter(function(el, _, arr){
    var elIsComp = !!el.getAttribute('data-pf-component');
    if(elIsComp) return true;
    // Drop untagged inner child if its small explicit [data-pf-component] ancestor is already selected
    return !arr.some(function(anc){
      return anc !== el && anc.contains(el) && !!anc.getAttribute('data-pf-component') && getViewportRatio(anc) < 0.25;
    });
  });
}

function getTargetAtPoint(clientX, clientY, fallbackNode, drillDown){
  if(typeof document.elementsFromPoint === 'function'){
    var stack = document.elementsFromPoint(clientX, clientY);
    var bestComp = null;
    var bestImg = null;
    for(var i = 0; i < stack.length; i++){
      var n = stack[i];
      if(isInsideOverlay(n) || n === document.body || n === document.documentElement) continue;
      var t = getEditableTarget(n, drillDown);
      if(!t) continue;
      var isComp = !!t.getAttribute('data-pf-component');
      var isImg = t.tagName === 'IMG' || t.tagName === 'CANVAS';
      if(isImg && !bestImg) bestImg = t;
      if(isComp && getViewportRatio(t) < 0.35 && !bestComp){
        bestComp = t;
        break;
      }
    }
    if(bestComp) return bestComp;
    if(bestImg) return bestImg;
  }
  return getEditableTarget(fallbackNode, drillDown);
}

document.addEventListener('dragstart', function(e){
  if(!active) return;
  e.preventDefault();
}, true);

document.addEventListener('mousemove', function(e){
  if(!active) return;
  ensureMounted();
  if(dragMode === 'marquee'){
    e.preventDefault();
    var left = Math.min(startX, e.clientX);
    var top = Math.min(startY, e.clientY);
    var width = Math.abs(e.clientX - startX);
    var height = Math.abs(e.clientY - startY);
    if(width > 4 || height > 4) dragMoved = true;
    marqueeBox.style.left = left + 'px';
    marqueeBox.style.top = top + 'px';
    marqueeBox.style.width = width + 'px';
    marqueeBox.style.height = height + 'px';
    return;
  }
  if(dragMode && selectedEls.length > 0){
    e.preventDefault();
    var dx = Math.round(e.clientX - startX);
    var dy = Math.round(e.clientY - startY);
    if(!dragMoved && Math.abs(dx) < 3 && Math.abs(dy) < 3) return;
    dragMoved = true;
    if(dragMode === 'move'){
      groupBase.forEach(function(item){
        var ndx = item.dx + dx;
        var ndy = item.dy + dy;
        item.el.style.setProperty('position', 'relative', 'important');
        item.el.style.setProperty('transform', 'translate(' + ndx + 'px, ' + ndy + 'px)', 'important');
        item.el.style.setProperty('z-index', '10');
        var p = getPatch(item.pfId, item.el);
        p.dx = ndx;
        p.dy = ndy;
      });
    } else if(selectedEls.length === 1){
      var el1 = selectedEls[0];
      var pfId1 = el1.getAttribute('data-pf-id');
      var p1 = getPatch(pfId1, el1);
      if(dragMode === 'resize-e' || dragMode === 'resize-se'){
        var nw = Math.max(24, baseW + dx);
        el1.style.setProperty('width', nw + 'px', 'important');
        el1.style.setProperty('max-width', 'none', 'important');
        p1.width = nw;
      }
      if(dragMode === 'resize-s' || dragMode === 'resize-se'){
        var nh = Math.max(18, baseH + dy);
        el1.style.setProperty('height', nh + 'px', 'important');
        p1.height = nh;
      }
    }
    syncSelectionBoxes();
    hoverBox.style.display = 'none';
    return;
  }
  var t = getTargetAtPoint(e.clientX, e.clientY, e.target, e.altKey);
  hoveredEl = t;
  syncHoverBox(t);
}, true);

document.addEventListener('mousedown', function(e){
  if(!active || e.button !== 0) return;
  if(isInsideOverlay(e.target)) return;
  if(e.target && e.target.isContentEditable) return;
  ensureMounted();
  hydrateDynamicComponents();

  var multiKey = !!(e.ctrlKey || e.metaKey || e.shiftKey);
  var t = getTargetAtPoint(e.clientX, e.clientY, e.target, e.altKey);

  if(toolMode === 'marquee' || !t){
    e.preventDefault();
    e.stopPropagation();
    startMarquee(e, multiKey);
    return;
  }

  e.preventDefault();
  e.stopPropagation();

  var alreadyIdx = selectedEls.indexOf(t);
  if(multiKey){
    if(alreadyIdx !== -1){
      selectedEls.splice(alreadyIdx, 1);
    } else {
      selectedEls.push(t);
    }
    syncSelectionBoxes();
    hoverBox.style.display = 'none';
    emitSelection();
    return;
  }

  if(alreadyIdx === -1){
    selectedEls = [t];
  }
  syncSelectionBoxes();
  hoverBox.style.display = 'none';
  startMove(e);
  emitSelection();
}, true);

document.addEventListener('mouseup', function(e){
  if(!active || !dragMode) return;
  var mode = dragMode;
  dragMode = null;
  if(mode === 'marquee'){
    marqueeBox.style.display = 'none';
    if(dragMoved){
      var mRect = {
        left: Math.min(startX, e.clientX),
        top: Math.min(startY, e.clientY),
        right: Math.max(startX, e.clientX),
        bottom: Math.max(startY, e.clientY)
      };
      var hits = collectMarqueeHits(mRect);
      if(marqueeAdditive){
        hits.forEach(function(el){
          if(selectedEls.indexOf(el) === -1) selectedEls.push(el);
        });
      } else {
        selectedEls = hits;
      }
    } else if(!marqueeAdditive){
      selectedEls = [];
    }
    syncSelectionBoxes();
    emitSelection();
    return;
  }
  syncSelectionBoxes();
  emitSelection();
}, true);

document.addEventListener('click', function(e){
  if(!active) return;
  if(e.target && e.target.isContentEditable) return;
  e.preventDefault();
  e.stopPropagation();
}, true);

document.addEventListener('dblclick', function(e){
  if(!active) return;
  var t = getEditableTarget(e.target, true);
  if(!t) return;
  e.preventDefault();
  e.stopPropagation();
  selectedEls = [t];
  syncSelectionBoxes();
  t.contentEditable = 'true';
  t.focus();
  var onBlur = function(){
    t.contentEditable = 'false';
    t.removeEventListener('blur', onBlur);
    var pfId = t.getAttribute('data-pf-id');
    var p = getPatch(pfId, t);
    p.text = (t.innerText || t.textContent || '').trim();
    syncSelectionBoxes();
    emitSelection();
  };
  t.addEventListener('blur', onBlur);
}, true);

window.addEventListener('scroll', function(){ if(active) syncSelectionBoxes(); }, true);
window.addEventListener('resize', function(){ if(active) syncSelectionBoxes(); });

window.addEventListener('message', function(e){
  var d = e.data;
  if(!d || d.channel !== CH) return;
  if(d.type === 've_set_mode'){
    active = !!d.enabled;
    ensureMounted();
    setActiveStyle(active);
    uiRoot.style.display = active ? 'block' : 'none';
    if(active){
      hydrateDynamicComponents();
      startObserver();
      syncSelectionBoxes();
    } else {
      selectedEls = []; hoveredEl = null; dragMode = null;
      marqueeBox.style.display = 'none'; hoverBox.style.display = 'none';
      document.body.style.cursor = '';
      syncSelectionBoxes();
      emitSelection();
    }
  } else if(d.type === 've_set_tool'){
    toolMode = d.tool === 'marquee' ? 'marquee' : 'select';
    document.body.style.cursor = (active && toolMode === 'marquee') ? 'crosshair' : '';
  } else if(d.type === 've_deselect_id'){
    selectedEls = selectedEls.filter(function(el){ return el.getAttribute('data-pf-id') !== d.pf_id; });
    syncSelectionBoxes();
    emitSelection();
  } else if(d.type === 've_clear_selection'){
    selectedEls = [];
    syncSelectionBoxes();
    emitSelection();
  } else if(d.type === 've_reorder' && selectedEls.length === 1){
    var el = selectedEls[0];
    var delta = Number(d.delta) || 0;
    var parent = el.parentElement;
    if(!parent || !delta) return;
    var sibs = Array.prototype.slice.call(parent.children).filter(function(c){ return c.id !== '__pf_ve_root__'; });
    var idx = sibs.indexOf(el);
    var targetIdx = Math.max(0, Math.min(sibs.length - 1, idx + delta));
    if(targetIdx !== idx){
      if(targetIdx < idx) parent.insertBefore(el, sibs[targetIdx]);
      else parent.insertBefore(el, sibs[targetIdx].nextSibling);
      var pfId = el.getAttribute('data-pf-id');
      var p = getPatch(pfId, el);
      p.reorder_delta = (p.reorder_delta || 0) + (targetIdx - idx);
      syncSelectionBoxes();
      emitSelection();
    }
  } else if(d.type === 've_reset_selected' && selectedEls.length > 0){
    selectedEls.forEach(function(el){
      var pfId2 = el.getAttribute('data-pf-id');
      el.style.removeProperty('transform');
      el.style.removeProperty('position');
      el.style.removeProperty('width');
      el.style.removeProperty('height');
      el.style.removeProperty('max-width');
      delete patches[pfId2];
    });
    syncSelectionBoxes();
    emitSelection();
  }
});

// Handshake: notify parent as soon as probe script is ready so refresh/version switches never drop mode/tool
post('ve_ready', {});
})();</script>`
}
