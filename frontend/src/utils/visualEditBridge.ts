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
var presentMode = false;
var pickMode = false;
var toolMode = 'select'; // 'select' | 'marquee'
var selectedEls = [];
var hoveredEl = null;
var patches = {}; // pf_id -> latest cumulative patch for reading dx/dy
var patchLog = []; // ordered per-step VisualPatchOp[] so pendingPatches.length matches exact undoable steps
var undoStack = []; // capped at 50 entries
var MAX_UNDO = 50;
var pendingDragSnapshot = null;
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

// Active-mode style: unlock pointer-events ONLY on explicit components, role elements & media (never blanket [data-pf-id]
// which could re-enable invisible decorative glow overlays), and disable native browser image ghost-dragging.
var activeStyleEl = document.createElement('style');
activeStyleEl.id = '__pf_ve_active_style__';
activeStyleEl.textContent = '[data-pf-component], [data-pf-role="texture"], [data-pf-role="button"], [data-pf-role="textbox"], img, button, input, textarea, select, a, canvas { pointer-events: auto !important; } img { -webkit-user-drag: none !important; user-select: none !important; }';

var pickStyleEl = document.createElement('style');
pickStyleEl.id = '__pf_ve_pick_style__';
pickStyleEl.textContent = 'html, body, body * { cursor: crosshair !important; } [data-pf-component], [data-pf-role], img, button, input, textarea, select, a, canvas { pointer-events: auto !important; }';

var pickLayer = document.createElement('div');
pickLayer.id = '__pf_ve_pick_layer__';
pickLayer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483642;display:none;';
var pickHoverBox = document.createElement('div');
pickHoverBox.style.cssText = 'position:fixed;border:2px solid #0d99ff;box-shadow:inset 0 0 0 1px #ffffff, 0 0 0 3px rgba(13,153,255,0.25);background:rgba(13,153,255,0.10);pointer-events:none;display:none;border-radius:4px;box-sizing:border-box;';
var pickHoverBadge = document.createElement('div');
pickHoverBadge.style.cssText = 'position:absolute;top:-22px;left:-2px;background:#0d99ff;color:#fff;border:1px solid rgba(255,255,255,0.85);font:600 10px/16px system-ui,-apple-system,sans-serif;padding:1px 6px;border-radius:4px;white-space:nowrap;box-shadow:0 2px 8px rgba(0,0,0,0.28);';
pickHoverBox.appendChild(pickHoverBadge);
pickLayer.appendChild(pickHoverBox);

function setPickStyle(on){
  if(on){
    if(document.head && !document.getElementById('__pf_ve_pick_style__')){
      document.head.appendChild(pickStyleEl);
    }
    if(document.body && !document.getElementById('__pf_ve_pick_layer__')){
      document.body.appendChild(pickLayer);
    }
    pickLayer.style.display = 'block';
  } else {
    var ex = document.getElementById('__pf_ve_pick_style__');
    if(ex && ex.parentNode) ex.parentNode.removeChild(ex);
    pickHoverBox.style.display = 'none';
    pickLayer.style.display = 'none';
  }
}

function syncPickHover(el){
  if(!el || !pickMode || active){
    pickHoverBox.style.display = 'none';
    return;
  }
  var r = el.getBoundingClientRect();
  if(r.width < 4 || r.height < 4){
    pickHoverBox.style.display = 'none';
    return;
  }
  pickHoverBox.style.display = 'block';
  pickHoverBox.style.left = r.left + 'px';
  pickHoverBox.style.top = r.top + 'px';
  pickHoverBox.style.width = Math.max(4, r.width) + 'px';
  pickHoverBox.style.height = Math.max(4, r.height) + 'px';
  var role = detectElementRole(el);
  var roleTag = role === 'button' ? '按钮' : role === 'textbox' ? '文本框' : el.tagName === 'IMG' ? '贴图' : '区块';
  pickHoverBadge.textContent = roleTag + ' · ' + getComponentLabel(el);
}

var roleStyleEl = document.createElement('style');
roleStyleEl.id = '__pf_ve_role_style__';
roleStyleEl.textContent = '[data-pf-role="button"] { cursor: pointer; transition: transform 0.12s ease, filter 0.12s ease; } [data-pf-role="button"]:hover { filter: brightness(1.06); } [data-pf-role="button"]:active { transform: scale(0.98); } [data-pf-role="texture"] { pointer-events: none; user-select: none; } [data-pf-role="textbox"] { box-sizing: border-box; } @keyframes __pf_ping_pulse__ { 0% { box-shadow: inset 0 0 0 1.5px #ffffff, 0 0 0 2px rgba(59,130,246,0.65); } 50% { box-shadow: inset 0 0 0 1.5px #ffffff, 0 0 0 8px rgba(59,130,246,0.22); } 100% { box-shadow: inset 0 0 0 1.5px #ffffff, 0 0 0 2px rgba(59,130,246,0.65); } }';

var pingLayer = document.createElement('div');
pingLayer.id = '__pf_ve_ping_layer__';
pingLayer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483641;display:none;';
var pingTimer = null;
var pingFollowTimer = null;

function clearPing(){
  if(pingTimer){ clearTimeout(pingTimer); pingTimer = null; }
  if(pingFollowTimer){ clearTimeout(pingFollowTimer); pingFollowTimer = null; }
  pingLayer.innerHTML = '';
  pingLayer.style.display = 'none';
}

function showPingBox(el){
  if(!el || !document.body || !document.body.contains(el)) return;
  if(!document.getElementById('__pf_ve_ping_layer__')){
    document.body.appendChild(pingLayer);
  }
  var r = el.getBoundingClientRect();
  pingLayer.innerHTML = '';
  pingLayer.style.display = 'block';
  var box = document.createElement('div');
  box.style.cssText = 'position:fixed;border:2.5px solid #3b82f6;background:rgba(59,130,246,0.12);border-radius:5px;box-sizing:border-box;pointer-events:none;transition:opacity 0.25s ease;animation:__pf_ping_pulse__ 0.85s ease-in-out infinite;left:' + r.left + 'px;top:' + r.top + 'px;width:' + Math.max(6, r.width) + 'px;height:' + Math.max(6, r.height) + 'px;';
  var role = detectElementRole(el);
  var roleTag = role === 'button' ? '按钮' : role === 'textbox' ? '文本框' : '贴图';
  var badge = document.createElement('div');
  badge.style.cssText = 'position:absolute;top:-24px;left:-2px;background:#2563eb;color:#fff;border:1px solid rgba(255,255,255,0.9);font:600 10px/16px system-ui,-apple-system,sans-serif;padding:1px 7px;border-radius:4px;white-space:nowrap;box-shadow:0 2px 10px rgba(37,99,235,0.45);';
  badge.textContent = roleTag + ' · ' + getControlLabel(el, el.getAttribute('data-pf-id') || '');
  box.appendChild(badge);
  pingLayer.appendChild(box);
}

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
  if(document.head && !document.getElementById('__pf_ve_role_style__')){
    document.head.appendChild(roleStyleEl);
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
  return !!(el && el.closest && (el.closest('#__pf_ve_root__') || el.closest('#__pf_ve_ping_layer__') || el.closest('#__pf_ve_pick_layer__')));
}

/**
 * Hydrate any dynamically JS-rendered DOM elements (repeating cards/steps/rows, buttons,
 * images, or elements carrying data-pf-component) with runtime data-pf-id="pf_dyn_N"
 * so they are first-class selectable/draggable/marquee-selectable units.
 */
function hydrateDynamicComponents(){
  if(!document.body) return;
  var selector = '[data-pf-component], [data-pf-role], button, input, textarea, select, a, img, canvas, li, tr, article, section, [role="button"], [role="textbox"], [role="tab"], [role="listitem"], [class*="card"], [class*="item"], [class*="step"], [class*="protocol"], [class*="btn"], [class*="pill"], [class*="badge"], [class*="chip"], [class*="tile"], [class*="panel"], [class*="widget"]';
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
    if(timer) clearTimeout(timer);
    timer = setTimeout(function(){
      hydrateDynamicComponents();
      if(active) syncSelectionBoxes();
      emitControlsList();
    }, 150);
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

var TEXT_INPUT_TYPES = { text: 1, search: 1, email: 1, password: 1, tel: 1, url: 1, number: 1, '': 1 };
var BTN_INPUT_TYPES = { button: 1, submit: 1, reset: 1 };

function detectControlRole(el){
  if(!el || !el.tagName) return null;
  var explicit = (el.getAttribute && el.getAttribute('data-pf-role') || '').toLowerCase();
  if(explicit === 'texture') return null;
  if(explicit === 'button') return 'button';
  if(explicit === 'textbox') return 'textbox';
  var tag = el.tagName.toLowerCase();
  var roleAttr = (el.getAttribute && el.getAttribute('role') || '').toLowerCase();
  if(tag === 'button' || roleAttr === 'button') return 'button';
  if(tag === 'input'){
    var tp = (el.getAttribute('type') || 'text').toLowerCase();
    if(BTN_INPUT_TYPES[tp]) return 'button';
    if(TEXT_INPUT_TYPES[tp]) return 'textbox';
  }
  if(tag === 'textarea' || roleAttr === 'textbox') return 'textbox';
  return null;
}

function detectElementRole(el){
  return detectControlRole(el) || 'texture';
}

function getControlLabel(el, pfId){
  var aria = el.getAttribute && el.getAttribute('aria-label');
  if(aria && aria.trim()) return aria.trim().slice(0, 24);
  var rawTxt = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
  if(rawTxt) return rawTxt.length > 24 ? rawTxt.slice(0, 24) : rawTxt;
  var ph = el.getAttribute && el.getAttribute('placeholder');
  if(ph && ph.trim()) return ph.trim().slice(0, 24);
  var alt = el.getAttribute && el.getAttribute('alt');
  if(alt && alt.trim()) return alt.trim().slice(0, 24);
  var childImg = el.querySelector && el.querySelector('img[alt]');
  if(childImg && childImg.getAttribute('alt') && childImg.getAttribute('alt').trim()){
    return childImg.getAttribute('alt').trim().slice(0, 24);
  }
  return pfId;
}

function readControlConstraints(node){
  var constraints = [];
  if(node.matches(':disabled')) constraints.push('禁用态: 当前不可操作。');
  if(node.readOnly) constraints.push('只读: 当前内容不可修改。');
  if(node.required && node.willValidate) constraints.push('必填: 该项为必填项。');
  if(node.maxLength >= 0 && node.matches('textarea,input[type="text"],input:not([type]),input[type="search"],input[type="tel"],input[type="url"],input[type="email"],input[type="password"]')){
    constraints.push('输入限制: 最多输入' + node.maxLength + '个字符。');
  }
  return constraints.join(' | ');
}

function readControlLogic(node){
  var rawLogic = (node.getAttribute('data-pf-logic') || '').trim();
  for(var ci = 0; !rawLogic && ci < node.children.length; ci++){
    rawLogic = (node.children[ci].getAttribute('data-pf-logic') || '').trim();
  }
  if(rawLogic) return rawLogic.slice(0, 600);
  var title = (node.getAttribute('title') || '').trim();
  return title ? '悬停: ' + title.slice(0, 200) : undefined;
}

function scanPageControls(){
  if(!document.body) return [];
  var out = [];
  function walk(node){
    if(!node || node.nodeType !== 1) return;
    if(node.id === '__pf_ve_root__' || node.id === '__pf_ve_ping_layer__' || node.id === '__pf_ve_pick_layer__') return;
    var tag = node.tagName.toLowerCase();
    if(tag === 'script' || tag === 'style' || tag === 'noscript' || tag === 'template') return;
    var cs = window.getComputedStyle(node);
    if(cs.display === 'none' || cs.visibility === 'hidden') return;
    var explicit = (node.getAttribute('data-pf-role') || '').toLowerCase();
    if(explicit === 'texture') return;
    var role = detectControlRole(node);
    if(role){
      var pfId = node.getAttribute('data-pf-id');
      if(!pfId){
        dynCounter += 1;
        pfId = 'pf_dyn_' + dynCounter;
        node.setAttribute('data-pf-id', pfId);
      }
      out.push({
        pf_id: pfId,
        role: role,
        label: getControlLabel(node, pfId),
        outer_html: (node.outerHTML || '').slice(0, 12000),
        data_action: (node.getAttribute && node.getAttribute('data-action')) || '',
        logic: readControlLogic(node),
        constraints: readControlConstraints(node)
      });
      // Atomic swallow rule: stop recursing into children once a control node is matched
      return;
    }
    var children = node.children;
    for(var i = 0; i < children.length; i++){
      walk(children[i]);
    }
  }
  walk(document.body);
  return out;
}

function emitControlsList(){
  post('ve_controls_list', { controls: scanPageControls() });
}

function convertElementRoleInDom(el, targetRole){
  if(!el || !el.parentNode) return el;
  var tag = (el.tagName || '').toLowerCase();
  var origSrc = el.getAttribute('data-pf-origin-src') || '';
  var origAlt = el.getAttribute('data-pf-origin-alt') || '';
  var origText = el.getAttribute('data-pf-origin-text') || '';
  if(!origSrc && tag === 'img' && el.getAttribute('src')){
    origSrc = el.getAttribute('src') || '';
    origAlt = el.getAttribute('alt') || '';
  }
  if(!origText){
    origText = (tag === 'input' ? (el.value || el.placeholder || '') : (el.innerText || el.textContent || '')).replace(/\\s+/g, ' ').trim() || origAlt;
  }
  if(targetRole === 'button' && tag !== 'input' && tag !== 'textarea'){
    if(origSrc) el.setAttribute('data-pf-origin-src', origSrc);
    if(origAlt) el.setAttribute('data-pf-origin-alt', origAlt);
    if(origText) el.setAttribute('data-pf-origin-text', origText.slice(0, 200));
    el.setAttribute('data-pf-role', 'button');
    if(tag !== 'button'){
      el.setAttribute('role', 'button');
      if(!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
    }
    if(!el.getAttribute('aria-label') && origText){
      el.setAttribute('aria-label', origText.slice(0, 60));
    }
    el.style.cursor = 'pointer';
    return el;
  }
  if(targetRole === 'texture' && tag !== 'button' && tag !== 'input' && tag !== 'textarea'){
    el.setAttribute('data-pf-role', 'texture');
    if(el.getAttribute('role') === 'button') el.removeAttribute('role');
    if(el.getAttribute('tabindex') === '0') el.removeAttribute('tabindex');
    if(el.style.cursor === 'pointer') el.style.removeProperty('cursor');
    return el;
  }
  var r = el.getBoundingClientRect();
  var cs = window.getComputedStyle(el);
  var nextEl;
  if(targetRole === 'button'){
    nextEl = document.createElement('button');
    nextEl.type = 'button';
  } else if(targetRole === 'textbox'){
    nextEl = document.createElement('input');
    nextEl.type = 'text';
  } else {
    nextEl = document.createElement(origSrc ? 'img' : 'div');
  }
  var keepAttrs = ['id', 'class', 'style', 'data-pf-id', 'data-pf-component', 'aria-label', 'title'];
  for(var k = 0; k < keepAttrs.length; k++){
    var v = el.getAttribute(keepAttrs[k]);
    if(v) nextEl.setAttribute(keepAttrs[k], v);
  }
  if(origSrc) nextEl.setAttribute('data-pf-origin-src', origSrc);
  if(origAlt) nextEl.setAttribute('data-pf-origin-alt', origAlt);
  if(origText) nextEl.setAttribute('data-pf-origin-text', origText.slice(0, 200));
  nextEl.setAttribute('data-pf-role', targetRole);
  if(r.width > 0 && !nextEl.style.width) nextEl.style.width = Math.round(r.width) + 'px';
  if(r.height > 0 && !nextEl.style.height) nextEl.style.height = Math.round(r.height) + 'px';
  if(cs.position && cs.position !== 'static' && !nextEl.style.position){
    nextEl.style.position = cs.position;
  }

  if(targetRole === 'button'){
    if(origSrc){
      nextEl.style.padding = '0';
      nextEl.style.border = 'none';
      nextEl.style.background = 'transparent';
      nextEl.style.cursor = 'pointer';
      var im = document.createElement('img');
      im.src = origSrc;
      im.alt = origAlt;
      im.style.cssText = 'width:100%;height:100%;object-fit:contain;display:block;pointer-events:none;';
      nextEl.appendChild(im);
    } else {
      if(tag !== 'input' && tag !== 'textarea' && tag !== 'img' && el.children.length > 0){
        while(el.firstChild) nextEl.appendChild(el.firstChild);
      } else {
        nextEl.textContent = origText || '按钮';
      }
    }
  } else if(targetRole === 'textbox'){
    nextEl.placeholder = (origText || origAlt || '请输入...').slice(0, 80);
    if(tag === 'input' && el.value) nextEl.value = el.value;
    if(!nextEl.style.padding) nextEl.style.padding = '0 8px';
    if(!nextEl.style.border || nextEl.style.border === 'none') nextEl.style.border = '1px solid rgba(148,163,184,0.6)';
    if(!nextEl.style.borderRadius) nextEl.style.borderRadius = '6px';
    if(!nextEl.style.background && !nextEl.style.backgroundColor) nextEl.style.backgroundColor = 'rgba(255,255,255,0.92)';
    if(!nextEl.style.color) nextEl.style.color = '#0f172a';
  } else {
    if(origSrc){
      nextEl.src = origSrc;
      nextEl.alt = origAlt;
    } else {
      if(tag !== 'input' && tag !== 'textarea' && tag !== 'img' && el.children.length > 0){
        while(el.firstChild) nextEl.appendChild(el.firstChild);
      } else {
        nextEl.textContent = origText;
      }
    }
  }
  el.parentNode.replaceChild(nextEl, el);
  return nextEl;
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
  if(tag === 'button' || tag === 'input' || tag === 'textarea' || tag === 'img' || tag === 'a' || tag === 'li' || tag === 'canvas') return true;
  var cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
  if(/(card|protocol|step|item|pill|badge|btn|chip|tile|tab|row)/.test(cls)) return true;
  return false;
}

function isInteractiveControl(el){
  if(!el || !el.tagName) return false;
  if(getViewportRatio(el) >= 0.25) return false;
  var pfRole = (el.getAttribute && el.getAttribute('data-pf-role') || '').toLowerCase();
  if(pfRole === 'texture') return false;
  var tag = el.tagName.toLowerCase();
  var roleAttr = (el.getAttribute && el.getAttribute('role') || '').toLowerCase();
  if(tag === 'button' || tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'a' || roleAttr === 'button' || pfRole === 'button' || pfRole === 'textbox'){
    return true;
  }
  var detected = detectControlRole(el);
  return detected === 'button' || detected === 'textbox';
}

function isOpaqueBackdrop(el){
  if(!el || el === document.body || el === document.documentElement || isInsideOverlay(el)) return false;
  var roleAttr = (el.getAttribute && el.getAttribute('role') || '').toLowerCase();
  var ariaModal = (el.getAttribute && el.getAttribute('aria-modal') || '').toLowerCase();
  if(roleAttr === 'dialog' || ariaModal === 'true') return true;
  var cs = window.getComputedStyle(el);
  if((cs.position === 'fixed' || cs.position === 'absolute') && getViewportRatio(el) >= 0.5){
    var bg = cs.backgroundColor || '';
    if(bg && bg !== 'transparent' && !/^rgba\\([^,]+,[^,]+,[^,]+,\\s*0(\\.0+)?\\)$/.test(bg)){
      return true;
    }
  }
  return false;
}

function findEnclosingInteractiveControl(node){
  var cur = node;
  while(cur && cur !== document.body && cur !== document.documentElement){
    if(isInsideOverlay(cur)) return null;
    if(isInteractiveControl(cur)){
      if(!cur.getAttribute('data-pf-id')){
        dynCounter += 1;
        cur.setAttribute('data-pf-id', 'pf_dyn_' + dynCounter);
      }
      return cur;
    }
    cur = cur.parentElement;
  }
  return null;
}

function getEditableTarget(node, drillDown){
  var cur = node;
  var firstPf = null;
  var firstControl = null;
  var firstComp = null;
  var firstCard = null;
  while(cur && cur !== document.body && cur !== document.documentElement){
    if(cur.id === '__pf_ve_root__') return null;
    if(cur.getAttribute){
      var hasId = !!cur.getAttribute('data-pf-id');
      var hasComp = !!cur.getAttribute('data-pf-component');
      if(!firstPf && hasId) firstPf = cur;
      if(!firstControl && isInteractiveControl(cur)){
        if(!hasId){
          dynCounter += 1;
          cur.setAttribute('data-pf-id', 'pf_dyn_' + dynCounter);
        }
        firstControl = cur;
      }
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
  // Never let a larger outer [data-pf-component] container swallow an inner interactive control
  if(firstControl) return firstControl;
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

function syncHoverBox(el, forceShow){
  if(!el || (!active && !forceShow) || (active && selectedEls.indexOf(el) !== -1)){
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
    box.style.cssText = 'position:fixed;border:2.5px solid #3b82f6;box-shadow:inset 0 0 0 1.5px #ffffff, 0 0 0 4px rgba(59,130,246,0.28);background:rgba(59,130,246,0.08);pointer-events:none;border-radius:4px;box-sizing:border-box;left:' + r.left + 'px;top:' + r.top + 'px;width:' + Math.max(4, r.width) + 'px;height:' + Math.max(4, r.height) + 'px;';
    var b = document.createElement('div');
    var pfId = el.getAttribute('data-pf-id') || '';
    var p = patches[pfId] || {};
    var delta = (p.dx || p.dy) ? (' · Δ(' + (p.dx||0) + ',' + (p.dy||0) + ')') : '';
    var role = detectElementRole(el);
    var roleTag = role === 'button' ? '按钮' : role === 'textbox' ? '文本框' : '贴图';
    var prefix = selectedEls.length > 1 ? ((i + 1) + '. ') : '';
    b.style.cssText = 'position:absolute;top:-24px;left:-2px;background:#2563eb;color:#fff;border:1px solid rgba(255,255,255,0.85);font:600 10px/16px system-ui,-apple-system,sans-serif;padding:1px 7px;border-radius:4px;white-space:nowrap;box-shadow:0 2px 8px rgba(0,0,0,0.35);';
    b.textContent = prefix + roleTag + ' · ' + getComponentLabel(el) + delta;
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

function captureUndoEntry(els){
  var snaps = [];
  (els || []).forEach(function(el){
    if(!el || !el.parentNode) return;
    var pfId = el.getAttribute('data-pf-id') || '';
    var parent = el.parentNode;
    var idx = Array.prototype.indexOf.call(parent.children, el);
    snaps.push({
      pfId: pfId,
      parent: parent,
      index: idx,
      html: el.outerHTML
    });
  });
  return {
    patchesBefore: JSON.parse(JSON.stringify(patches)),
    patchLogBefore: JSON.parse(JSON.stringify(patchLog)),
    selectedIds: selectedEls.map(function(el){ return el.getAttribute('data-pf-id') || ''; }).filter(Boolean),
    snapshots: snaps
  };
}

function pushUndoEntry(entry){
  if(!entry) return;
  undoStack.push(entry);
  if(undoStack.length > MAX_UNDO) undoStack.shift();
}

function performUndoLast(){
  if(undoStack.length === 0) return;
  var entry = undoStack.pop();
  patches = entry.patchesBefore || {};
  patchLog = entry.patchLogBefore || [];
  for(var i = entry.snapshots.length - 1; i >= 0; i--){
    var s = entry.snapshots[i];
    if(!s.parent || !document.body.contains(s.parent)) continue;
    var live = s.pfId ? document.querySelector('[data-pf-id="' + String(s.pfId).replace(/"/g, '') + '"]') : null;
    var tpl = document.createElement('template');
    tpl.innerHTML = s.html;
    var restored = tpl.content.firstElementChild;
    if(!restored) continue;
    if(live && live.parentNode === s.parent){
      s.parent.replaceChild(restored, live);
      var curIdx = Array.prototype.indexOf.call(s.parent.children, restored);
      if(s.index >= 0 && curIdx !== s.index){
        var refNode = s.parent.children[s.index + (curIdx < s.index ? 1 : 0)] || null;
        s.parent.insertBefore(restored, refNode);
      }
    } else {
      if(live && live.parentNode) live.parentNode.removeChild(live);
      var targetBefore = s.parent.children[s.index] || null;
      s.parent.insertBefore(restored, targetBefore);
    }
  }
  selectedEls = [];
  (entry.selectedIds || []).forEach(function(id){
    var found = document.querySelector('[data-pf-id="' + String(id).replace(/"/g, '') + '"]');
    if(found) selectedEls.push(found);
  });
  syncSelectionBoxes();
  emitSelection();
  emitControlsList();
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
    role: detectElementRole(el),
    rect: {
      x: Math.round(r.left),
      y: Math.round(r.top),
      w: Math.round(r.width),
      h: Math.round(r.height)
    },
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
    logic: readControlLogic(el),
    constraints: readControlConstraints(el),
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
    patches: patchLog,
    patchCount: patchLog.length,
    undoCount: undoStack.length,
    dragging: !!(dragMode && dragMoved)
  });
}

function startMove(e){
  dragMode = 'move';
  dragMoved = false;
  startX = e.clientX;
  startY = e.clientY;
  pendingDragSnapshot = captureUndoEntry(selectedEls);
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
  pendingDragSnapshot = captureUndoEntry(selectedEls);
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
  if(drillDown) return getEditableTarget(fallbackNode, true);
  if(typeof document.elementsFromPoint === 'function'){
    var stack = document.elementsFromPoint(clientX, clientY);
    var controls = [];
    var bestComp = null;
    var bestImg = null;
    for(var i = 0; i < stack.length; i++){
      var n = stack[i];
      if(isInsideOverlay(n) || n === document.body || n === document.documentElement) continue;
      if(isOpaqueBackdrop(n)){
        var modalCtrl = findEnclosingInteractiveControl(n);
        if(modalCtrl && controls.indexOf(modalCtrl) === -1) controls.push(modalCtrl);
        break;
      }
      var ctrl = findEnclosingInteractiveControl(n);
      if(ctrl && controls.indexOf(ctrl) === -1){
        controls.push(ctrl);
      }
      var t = getEditableTarget(n, false);
      if(!t) continue;
      var isComp = !!t.getAttribute('data-pf-component');
      var isImg = t.tagName === 'IMG' || t.tagName === 'CANVAS';
      if(isImg && !bestImg) bestImg = t;
      if(isComp && getViewportRatio(t) < 0.35 && !bestComp){
        bestComp = t;
      }
    }
    if(controls.length > 0){
      var bestCtrl = controls[0];
      var bestArea = Infinity;
      for(var c = 0; c < controls.length; c++){
        var cr = controls[c].getBoundingClientRect();
        var area = Math.max(1, cr.width * cr.height);
        if(area < bestArea){
          bestArea = area;
          bestCtrl = controls[c];
        }
      }
      return bestCtrl;
    }
    if(bestComp) return bestComp;
    if(bestImg) return bestImg;
  }
  return getEditableTarget(fallbackNode, drillDown);
}

function showDefineHighlight(el, durationMs){
  ensureMounted();
  clearPing();
  if(!el) return;
  showPingBox(el);
  pingFollowTimer = setTimeout(function(){ showPingBox(el); }, 240);
  pingTimer = setTimeout(function(){
    var firstBox = pingLayer.firstElementChild;
    if(firstBox) firstBox.style.opacity = '0';
    setTimeout(clearPing, 260);
  }, durationMs || 10000);
}

document.addEventListener('dragstart', function(e){
  if(!active) return;
  e.preventDefault();
}, true);

document.addEventListener('mousemove', function(e){
  if(pickMode && !active){
    ensureMounted();
    var pt = getTargetAtPoint(e.clientX, e.clientY, e.target, e.altKey);
    if(!pt && e.target && e.target.nodeType === 1 && !isInsideOverlay(e.target) && !isPageBackground(e.target)){
      pt = e.target;
    }
    syncPickHover(pt);
    return;
  }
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
    if(!dragMoved){
      dragMoved = true;
      post('ve_drag_state', { dragging: true });
    }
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
  if(e.button === 0){
    post('ve_canvas_pointerdown', {});
  }
  if(e.button === 1){
    e.preventDefault();
    e.stopPropagation();
    post('ve_middle_pan_start', { screenX: e.screenX, screenY: e.screenY });
    return;
  }
  if(pickMode && !active){
    if(e.button !== 0) return;
    if(isInsideOverlay(e.target)) return;
    e.preventDefault();
    e.stopPropagation();
    hydrateDynamicComponents();
    var pt = getTargetAtPoint(e.clientX, e.clientY, e.target, e.altKey);
    if(!pt && e.target && e.target.nodeType === 1 && !isPageBackground(e.target)){
      pt = e.target;
    }
    if(!pt) return;
    var pfId = pt.getAttribute('data-pf-id');
    if(!pfId){
      dynCounter += 1;
      pfId = 'pf_dyn_' + dynCounter;
      pt.setAttribute('data-pf-id', pfId);
    }
    var r = pt.getBoundingClientRect();
    var pickedRole = detectElementRole(pt);
    post('ve_pick_element', {
      pf_id: pfId,
      tag: pt.tagName.toLowerCase(),
      role: pickedRole,
      label: getControlLabel(pt, pfId),
      component_name: getComponentLabel(pt),
      text: (pt.innerText || pt.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60),
      outer_html: (pt.outerHTML || '').slice(0, 12000),
      data_action: (pt.getAttribute && pt.getAttribute('data-action')) || '',
      width: Math.round(r.width),
      height: Math.round(r.height),
      x: Math.round(r.left),
      y: Math.round(r.top),
      shiftKey: !!e.shiftKey
    });
    if(pickedRole === 'button' || pickedRole === 'textbox'){
      post('ve_define_focus', { pf_id: pfId });
      showDefineHighlight(pt, 10000);
    } else {
      clearPing();
      post('ve_define_focus', { pf_id: null });
    }
    return;
  }
  if(!active){
    if(e.button === 0 && !presentMode && !isInsideOverlay(e.target)){
      hydrateDynamicComponents();
      var hit = getTargetAtPoint(e.clientX, e.clientY, e.target, false);
      var hitRole = hit ? detectControlRole(hit) : null;
      if(hit && (hitRole === 'button' || hitRole === 'textbox')){
        var hitId = hit.getAttribute('data-pf-id');
        if(!hitId){
          dynCounter += 1;
          hitId = 'pf_dyn_' + dynCounter;
          hit.setAttribute('data-pf-id', hitId);
        }
        post('ve_define_focus', { pf_id: hitId });
        showDefineHighlight(hit, 10000);
      } else {
        clearPing();
        post('ve_define_focus', { pf_id: null });
      }
    } else {
      clearPing();
    }
    return;
  }
  if(e.button !== 0) return;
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
  var wasMoved = dragMoved;
  dragMode = null;
  dragMoved = false;
  if(wasMoved) post('ve_drag_state', { dragging: false });
  if(mode === 'marquee'){
    marqueeBox.style.display = 'none';
    if(wasMoved){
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
    emitControlsList();
    return;
  }
  if(wasMoved && pendingDragSnapshot){
    pushUndoEntry(pendingDragSnapshot);
    if(mode === 'move'){
      groupBase.forEach(function(item){
        var p = patches[item.pfId];
        if(p){
          patchLog.push({
            pf_id: item.pfId,
            component_name: p.component_name,
            dx: p.dx,
            dy: p.dy
          });
        }
      });
    } else if(selectedEls.length === 1){
      var pfIdR = selectedEls[0].getAttribute('data-pf-id');
      var pR = patches[pfIdR];
      if(pR){
        patchLog.push({
          pf_id: pfIdR,
          component_name: pR.component_name,
          width: pR.width,
          height: pR.height
        });
      }
    }
  }
  pendingDragSnapshot = null;
  syncSelectionBoxes();
  emitSelection();
}, true);

document.addEventListener('contextmenu', function(e){
  if(presentMode) return;
  if(isInsideOverlay(e.target)) return;
  e.preventDefault();
  e.stopPropagation();
  ensureMounted();
  hydrateDynamicComponents();
  var stack = typeof document.elementsFromPoint === 'function' ? document.elementsFromPoint(e.clientX, e.clientY) : [e.target];
  var layers = [];
  var seen = [];
  for(var i = 0; i < stack.length; i++){
    var n = stack[i];
    if(!n || n.nodeType !== 1 || isInsideOverlay(n) || n === document.body || n === document.documentElement) continue;
    if(isOpaqueBackdrop(n)){
      var backdropCtrl = findEnclosingInteractiveControl(n);
      if(backdropCtrl && seen.indexOf(backdropCtrl) === -1) seen.push(backdropCtrl);
      break;
    }
    if(isPageBackground(n) || getViewportRatio(n) >= 0.92) continue;
    var candidate = findEnclosingInteractiveControl(n) || n;
    if(seen.indexOf(candidate) !== -1) continue;
    var cr = candidate.getBoundingClientRect();
    if(cr.width < 6 || cr.height < 6) continue;
    seen.push(candidate);
    var lid = candidate.getAttribute('data-pf-id');
    if(!lid){
      dynCounter += 1;
      lid = 'pf_dyn_' + dynCounter;
      candidate.setAttribute('data-pf-id', lid);
    }
    var ctrlRole = detectControlRole(candidate);
    var layerRole = ctrlRole === 'button' ? 'button'
      : ctrlRole === 'textbox' ? 'textbox'
      : candidate.tagName === 'IMG' || candidate.tagName === 'CANVAS' || (candidate.getAttribute('data-pf-role') || '').toLowerCase() === 'texture' ? 'texture'
      : candidate.getAttribute('data-pf-component') ? 'component'
      : 'texture';
    layers.push({
      pf_id: lid,
      role: layerRole,
      label: getComponentLabel(candidate),
      tag: candidate.tagName.toLowerCase(),
      width: Math.round(cr.width),
      height: Math.round(cr.height)
    });
    if(layers.length >= 8) break;
  }
  if(layers.length > 0){
    post('ve_context_layers', {
      clientX: e.clientX,
      clientY: e.clientY,
      layers: layers
    });
  }
}, true);

document.addEventListener('auxclick', function(e){
  if(e.button === 1){
    e.preventDefault();
    e.stopPropagation();
  }
}, true);

document.addEventListener('click', function(e){
  if(pickMode && !active){
    e.preventDefault();
    e.stopPropagation();
    return;
  }
  if(!active) return;
  if(e.target && e.target.isContentEditable) return;
  e.preventDefault();
  e.stopPropagation();
}, true);

// Ctrl/Cmd + Wheel zoom forwarding so zooming works smoothly even when pointer is inside iframe
window.addEventListener('wheel', function(e){
  if(e.ctrlKey || e.metaKey){
    e.preventDefault();
    post('ve_wheel_zoom', { deltaY: e.deltaY });
  }
}, { passive: false, capture: true });

// Keyboard shortcuts forwarding from iframe (Esc, Alt+S, Space pan, Shift+1 fit)
function isTypingEl(el){
  if(!el || el.nodeType !== 1) return false;
  var tag = (el.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || !!el.isContentEditable;
}
window.addEventListener('keydown', function(e){
  if(e.key === 'Escape'){
    if(pickMode){
      e.preventDefault();
      post('ve_pick_escape', {});
      return;
    }
    post('ve_hotkey', { action: 'escape' });
    return;
  }
  if(e.altKey && (e.key === 's' || e.key === 'S')){
    e.preventDefault();
    post('ve_toggle_pick_shortcut', {});
    return;
  }
  if(!isTypingEl(e.target)){
    if((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'z' || e.key === 'Z')){
      e.preventDefault();
      post('ve_hotkey', { action: 'undo' });
    } else if(e.altKey && (e.key === '1' || e.key === '2' || e.key === '3')){
      e.preventDefault();
      post('ve_hotkey', { action: 'mode_' + e.key });
    } else if(e.key === '?'){
      e.preventDefault();
      post('ve_hotkey', { action: 'shortcuts' });
    } else if(e.code === 'Space' && !e.repeat){
      e.preventDefault();
      post('ve_space_pan', { active: true });
    } else if(e.shiftKey && (e.key === '!' || e.code === 'Digit1')){
      e.preventDefault();
      post('ve_fit_canvas', {});
    }
  }
}, true);
window.addEventListener('keyup', function(e){
  if(e.code === 'Space'){
    post('ve_space_pan', { active: false });
  }
}, true);

document.addEventListener('dblclick', function(e){
  if(!active) return;
  var t = getEditableTarget(e.target, true);
  if(!t || t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'IMG') return;
  e.preventDefault();
  e.stopPropagation();
  selectedEls = [t];
  syncSelectionBoxes();
  var textSnap = captureUndoEntry([t]);
  var origTxt = (t.innerText || t.textContent || '').trim();
  t.contentEditable = 'true';
  t.focus();
  var onBlur = function(){
    t.contentEditable = 'false';
    t.removeEventListener('blur', onBlur);
    var nextTxt = (t.innerText || t.textContent || '').trim();
    if(nextTxt !== origTxt){
      pushUndoEntry(textSnap);
      var pfId = t.getAttribute('data-pf-id');
      var p = getPatch(pfId, t);
      p.text = nextTxt;
      patchLog.push({ pf_id: pfId, component_name: p.component_name, text: nextTxt });
    }
    syncSelectionBoxes();
    emitSelection();
    emitControlsList();
  };
  t.addEventListener('blur', onBlur);
}, true);

window.addEventListener('scroll', function(){ if(active) syncSelectionBoxes(); }, true);
window.addEventListener('resize', function(){ if(active) syncSelectionBoxes(); });

window.addEventListener('message', function(e){
  var d = e.data;
  if(!d || d.channel !== CH) return;
  if(d.type === 've_set_mode'){
    var wasActive = active;
    active = !!d.enabled;
    if(active && pickMode){
      pickMode = false;
      setPickStyle(false);
    }
    ensureMounted();
    setActiveStyle(active);
    uiRoot.style.display = active ? 'block' : 'none';
    if(active){
      hydrateDynamicComponents();
      startObserver();
      syncSelectionBoxes();
      emitControlsList();
    } else {
      selectedEls = []; hoveredEl = null; dragMode = null;
      marqueeBox.style.display = 'none'; hoverBox.style.display = 'none';
      document.body.style.cursor = '';
      syncSelectionBoxes();
      if(wasActive) emitSelection();
    }
  } else if(d.type === 've_set_present_mode'){
    presentMode = !!d.enabled;
    if(presentMode){
      clearPing();
      hoverBox.style.display = 'none';
    }
  } else if(d.type === 've_preview_hover_id'){
    ensureMounted();
    if(!d.pf_id){
      hoverBox.style.display = 'none';
      if(!active) uiRoot.style.display = 'none';
    } else {
      var prevEl = document.querySelector('[data-pf-id="' + String(d.pf_id).replace(/"/g, '') + '"]');
      if(prevEl){
        uiRoot.style.display = 'block';
        syncHoverBox(prevEl, true);
      }
    }
  } else if(d.type === 've_set_pick_mode'){
    pickMode = !!d.enabled && !active;
    ensureMounted();
    if(pickMode){
      hydrateDynamicComponents();
      setPickStyle(true);
    } else {
      setPickStyle(false);
    }
  } else if(d.type === 've_set_tool'){
    toolMode = d.tool === 'marquee' ? 'marquee' : 'select';
    document.body.style.cursor = (active && toolMode === 'marquee') ? 'crosshair' : '';
  } else if(d.type === 've_ping_id' && d.pf_id){
    ensureMounted();
    hydrateDynamicComponents();
    var pingEl = document.querySelector('[data-pf-id="' + String(d.pf_id).replace(/"/g, '') + '"]');
    if(pingEl){
      showDefineHighlight(pingEl, 10000);
    }
  } else if(d.type === 've_focus_id' && d.pf_id){
    hydrateDynamicComponents();
    var targetEl = document.querySelector('[data-pf-id="' + String(d.pf_id).replace(/"/g, '') + '"]');
    if(targetEl){
      selectedEls = [targetEl];
      syncSelectionBoxes();
      emitSelection();
      setTimeout(function(){ if(active) syncSelectionBoxes(); }, 280);
    }
  } else if(d.type === 've_convert_role' && d.targetRole){
    var roleTarget = d.targetRole;
    if(roleTarget !== 'texture' && roleTarget !== 'button' && roleTarget !== 'textbox') return;
    hydrateDynamicComponents();
    var convEl = d.pf_id
      ? document.querySelector('[data-pf-id="' + String(d.pf_id).replace(/"/g, '') + '"]')
      : (selectedEls.length === 1 ? selectedEls[0] : null);
    if(!convEl) return;
    var convId = convEl.getAttribute('data-pf-id');
    if(!convId){
      dynCounter += 1;
      convId = 'pf_dyn_' + dynCounter;
      convEl.setAttribute('data-pf-id', convId);
    }
    var roleSnap = captureUndoEntry([convEl]);
    var newEl = convertElementRoleInDom(convEl, roleTarget);
    if(newEl){
      pushUndoEntry(roleSnap);
      selectedEls = [newEl];
      var pRole = getPatch(convId, newEl);
      pRole.role_target = roleTarget;
      patchLog.push({ pf_id: convId, component_name: pRole.component_name, role_target: roleTarget });
      syncSelectionBoxes();
      emitSelection();
      emitControlsList();
    }
  } else if(d.type === 've_undo_last'){
    performUndoLast();
  } else if(d.type === 've_clear_undo'){
    undoStack = [];
    patchLog = [];
    patches = {};
  } else if(d.type === 've_deselect_id'){
    selectedEls = selectedEls.filter(function(el){ return el.getAttribute('data-pf-id') !== d.pf_id; });
    syncSelectionBoxes();
    emitSelection();
    emitControlsList();
  } else if(d.type === 've_clear_selection'){
    selectedEls = [];
    syncSelectionBoxes();
    emitSelection();
    emitControlsList();
  } else if(d.type === 've_reorder' && selectedEls.length === 1){
    var el = selectedEls[0];
    var delta = Number(d.delta) || 0;
    var parent = el.parentElement;
    if(!parent || !delta) return;
    var sibs = Array.prototype.slice.call(parent.children).filter(function(c){ return c.id !== '__pf_ve_root__'; });
    var idx = sibs.indexOf(el);
    var targetIdx = Math.max(0, Math.min(sibs.length - 1, idx + delta));
    if(targetIdx !== idx){
      pushUndoEntry(captureUndoEntry([el]));
      if(targetIdx < idx) parent.insertBefore(el, sibs[targetIdx]);
      else parent.insertBefore(el, sibs[targetIdx].nextSibling);
      var pfId = el.getAttribute('data-pf-id');
      var p = getPatch(pfId, el);
      var stepDelta = targetIdx - idx;
      p.reorder_delta = (p.reorder_delta || 0) + stepDelta;
      patchLog.push({ pf_id: pfId, component_name: p.component_name, reorder_delta: stepDelta });
      syncSelectionBoxes();
      emitSelection();
    }
  } else if(d.type === 've_reset_selected' && selectedEls.length > 0){
    pushUndoEntry(captureUndoEntry(selectedEls));
    selectedEls.forEach(function(el){
      var pfId2 = el.getAttribute('data-pf-id');
      el.style.removeProperty('transform');
      el.style.removeProperty('position');
      el.style.removeProperty('width');
      el.style.removeProperty('height');
      el.style.removeProperty('max-width');
      delete patches[pfId2];
      patchLog = patchLog.filter(function(item){ return item.pf_id !== pfId2; });
    });
    syncSelectionBoxes();
    emitSelection();
    emitControlsList();
  }
});

// Handshake: notify parent as soon as probe script is ready so refresh/version switches never drop mode/tool
ensureMounted();
hydrateDynamicComponents();
startObserver();
emitControlsList();
post('ve_ready', {});
})();</script>`
}
