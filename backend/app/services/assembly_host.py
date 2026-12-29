"""Deterministic, self-contained assembly of sandboxed frozen source pages."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
from collections.abc import Callable
from html import escape
from pathlib import Path

from app.schemas import AssemblyFlowSpec, validate_flow_spec_against_snapshots
from app.validator import build_preview_html, inject_offline_csp
from app.visual_editor import inject_pf_ids


def _script_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).replace("<", r"\u003c")


def _published(directory: Path) -> str:
    return (directory / "published.html").read_bytes().decode("utf-8")


def render_frozen_source_preview(
    snapshot_dir: Path,
    asset_resolver: Callable[[str], Path],
    *,
    referenced_hashes: list[str] | None = None,
) -> str:
    """Tag the exact same input as the host, before substituting preview images."""
    return build_preview_html(
        inject_pf_ids(_published(snapshot_dir)), referenced_hashes, asset_resolver
    )


def _flow(flow_spec: AssemblyFlowSpec | dict, snapshots: list[dict]) -> dict:
    spec = validate_flow_spec_against_snapshots(
        AssemblyFlowSpec.model_validate(flow_spec), snapshots
    )
    data = spec.model_dump(mode="json", by_alias=True)
    for item, transition in zip(data["transitions"], spec.transitions, strict=True):
        if transition.when:
            item["when"] = transition.when.model_dump(mode="json", exclude_unset=True)
    return data


def _hashes(snapshots: list[dict]) -> list[str]:
    return sorted({h for s in snapshots for h in s["asset_hashes"]})


def _bridge_document(raw: str, config: dict) -> str:
    html = inject_pf_ids(raw)
    bridge = (
        '<script data-pf-bridge="pf_flow_bridge.js">('
        + _BRIDGE
        + ")("
        + _script_json(config)
        + ");</script>"
    )
    anchor = re.search(r"<head\b[^>]*>|<script\b|<body\b", html, re.I)
    if anchor:
        offset = (
            anchor.end() if anchor[0].lower().startswith("<head") else anchor.start()
        )
    else:
        doctype = re.match(r"\s*<!doctype[^>]*>", html, re.I)
        offset = doctype.end() if doctype else 0
    return html[:offset] + bridge + html[offset:]


def build_assembly_host_html(
    flow_spec: AssemblyFlowSpec | dict,
    frozen_snapshots: list[dict],
    asset_resolver: Callable[[str], Path],
    *,
    include_offline_csp: bool = False,
) -> tuple[str, list[str]]:
    """Embed one copy of each shared asset and preserve independent frame runtimes."""
    flow = _flow(flow_spec, frozen_snapshots)
    assets = {}
    for h in _hashes(frozen_snapshots):
        path = asset_resolver(h)
        mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
        assets[h] = f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode(
            "ascii"
        )
    documents = []
    for snapshot in frozen_snapshots:
        key = snapshot["source_instance_id"]
        raw = _published(Path(snapshot["snapshot_dir"]))
        channel = hashlib.sha256((key + "\0" + raw).encode()).hexdigest()
        triggers = [
            dict(t["trigger"], id=t["id"])
            for t in flow["transitions"]
            if t["from"] == key
        ]
        config = {"instanceId": key, "channel": channel, "claimedTriggers": triggers}
        documents.append(
            {
                "instanceId": key,
                "channel": channel,
                "html": _bridge_document(raw, config),
            }
        )
    html = (
        '<!doctype html><html data-pf-assembly-host="1"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(flow['title'])}</title><style>{_STYLE}</style></head><body><script>\n"
        f"window.__PF_ASSETS__ = {_script_json(assets)};\n"
        f"const documents = {_script_json(documents)};\nconst flow = {_script_json(flow)};\n"
        f"{_RUNTIME}\n</script></body></html>"
    )
    return (inject_offline_csp(html) if include_offline_csp else html), list(assets)


def persist_assembly_version_src(
    target_src_dir: Path,
    flow_spec: AssemblyFlowSpec | dict,
    frozen_snapshots: list[dict],
    host_html: str,
) -> None:
    """Write editable assembly sources without server-local paths."""
    flow = _flow(flow_spec, frozen_snapshots)
    pages = target_src_dir / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    metadata = []
    for snapshot in frozen_snapshots:
        filename = snapshot["source_instance_id"] + ".html"
        shutil.copyfile(
            Path(snapshot["snapshot_dir"]) / "published.html", pages / filename
        )
        metadata.append(
            {k: v for k, v in snapshot.items() if k not in ("snapshot_dir", "nas_path")}
        )
    manifest = {
        "schema_version": 1,
        "snapshots": metadata,
        "referenced_hashes": _hashes(frozen_snapshots),
    }
    (target_src_dir / "index.html").write_bytes(host_html.encode())
    for name, data in (("assembly_flow", flow), ("assembly_manifest", manifest)):
        (target_src_dir / f"{name}.json").write_bytes(
            json.dumps(data, ensure_ascii=False, indent=2).encode()
        )


_BRIDGE = r"""
function ({instanceId, channel, claimedTriggers}) {
  const interactive = 'button,a,input,select,textarea,label,[role="button"],[onclick],[tabindex]';
  function locate(locator, path) {
    function find(selector) {
      try { return path ? path.find(el => el.matches(selector)) : document.querySelector(selector); }
      catch { return null; }
    }
    const {pf_id, selector, component_name, text} = locator;
    const tagged = pf_id && find('[data-pf-id=' + CSS.escape(pf_id) + ']');
    if (tagged) return [1, tagged];
    const selected = selector && find(selector);
    if (selected) return [2, selected];
    const component = component_name && find('[data-pf-component="' + CSS.escape(component_name) + '"]');
    if (component) return [3, component];
    if (text) {
      const candidates = path || Array.from(document.querySelectorAll('body *'));
      const el = candidates.find(node =>
        (path ? node.matches(interactive) : !node.childElementCount) &&
        (node.textContent.trim() || node.value) === text.trim());
      if (el) return [4, el];
    }
    return [Infinity, null];
  }
  for (const name of ['click','submit','change']) {
    window.addEventListener(name, event => {
      const path = event.composedPath().filter(node => node instanceof Element);
      const hits = claimedTriggers.filter(t => t.event === name)
        .map(t => [locate(t, path)[0], t]).filter(([rank]) => rank < Infinity)
        .sort(([a],[b]) => a-b);
      if (!hits.length) return;
      if (hits[0][1].policy === 'claim') {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
      parent.postMessage({type:'pf_flow_trigger', instanceId, channel, ids:hits.map(([,t]) => t.id)}, '*');
    }, {capture:true});
  }
  window.addEventListener('message', event => {
    const d = event.data;
    if (event.source !== parent || d?.channel !== channel || d.instanceId !== instanceId ||
        d.type !== 'pf_flow_patch') return;
    const p = d.patch;
    function apply() {
      const el = locate(p.locator)[1];
      if (!el) return false;
      if (p.text != null) el.textContent = p.text;
      if (p.value != null) el.value = p.value;
      if (p.visible != null) {
        el.hidden = !p.visible;
        el.style.display = p.visible ? '' : 'none';
      }
      if (p.add_class) el.classList.add(...p.add_class.split(/\s+/).filter(Boolean));
      if (p.remove_class) el.classList.remove(...p.remove_class.split(/\s+/).filter(Boolean));
      return true;
    }
    if (!apply()) {
      const observer = new MutationObserver(() => { if (apply()) observer.disconnect(); });
      observer.observe(document, {childList:true, subtree:true, attributes:true, characterData:true});
    }
  });
}
"""

_STYLE = """
html,body {margin:0;padding:0;width:100%;height:100%;overflow:hidden}
.pf-host-layer {position:absolute;inset:0;visibility:hidden;pointer-events:none;z-index:1}
.pf-host-layer.active {visibility:visible;pointer-events:auto;z-index:10}
iframe {display:block;border:0;width:100%;height:100%}
.pf-host-layer.backdrop {background:rgba(0,0,0,.45)}
.backdrop iframe {transform:scale(.92)}
"""

_RUNTIME = r"""
const frames = new Map(), stack = [], overlays = [];
const state = new Map(Object.entries(flow.initial_state));
let active = flow.entry;
function render() {
  for (const [id, {layer}] of frames) {
    const index = overlays.findIndex(o => o.target === id);
    layer.classList.toggle('active', id === active || index >= 0);
    layer.classList.toggle('backdrop', !!overlays[index]?.backdrop);
    layer.style.zIndex = index < 0 ? '' : String(20 + index);
  }
}
function closeOverlay(id) {
  const i = id == null ? overlays.length - 1 : overlays.findIndex(o => o.target === id);
  if (i >= 0) overlays.splice(i, 1);
}
function run(action) {
  const {target} = action;
  switch (action.type) {
    case 'navigate': stack.push(active); active = target; overlays.length = 0; break;
    case 'back': active = stack.pop() ?? active; overlays.length = 0; break;
    case 'openOverlay': closeOverlay(target); overlays.push(action); break;
    case 'closeOverlay': closeOverlay(target); break;
    case 'setState': state.set(action.key, action.value); break;
    case 'patchTarget': {
      const frame = frames.get(target);
      if (frame.ready) frame.send(action);
      else frame.pending.push(action);
      break;
    }
  }
}
function matches(when) {
  if (!when) return true;
  const value = state.get(when.state_key);
  return (!('equals' in when) || value === when.equals) &&
         (!('not_equals' in when) || value !== when.not_equals);
}
window.addEventListener('message', event => {
  const d = event.data;
  const frame = frames.get(d?.instanceId);
  if (!frame || event.source !== frame.iframe.contentWindow || d.channel !== frame.channel ||
      d.type !== 'pf_flow_trigger' || !Array.isArray(d.ids)) return;
  for (const id of d.ids) {
    const t = flow.transitions.find(t => t.id === id && t.from === d.instanceId);
    if (t && matches(t.when)) {
      t.actions.forEach(run);
      render();
      break;
    }
  }
});
for (const {instanceId, channel, html} of documents) {
  const layer = document.createElement('div');
  layer.className = 'pf-host-layer';
  layer.dataset.instanceId = instanceId;
  const iframe = document.createElement('iframe');
  iframe.setAttribute('sandbox','allow-scripts allow-forms');
  const frame = {layer, iframe, channel, ready:false, pending:[], send(patch) {
    iframe.contentWindow.postMessage({type:'pf_flow_patch', instanceId, channel, patch}, '*');
  }};
  frames.set(instanceId, frame);
  layer.append(iframe);
  document.body.append(layer);
  // Commit the full viewport before Chromium executes synchronous srcdoc scripts.
  iframe.getBoundingClientRect();
  iframe.addEventListener('load', () => {
    frame.ready = true;
    frame.pending.splice(0).forEach(frame.send);
  });
  layer.onclick = e => {
    if (e.target === layer && layer.classList.contains('backdrop')) { closeOverlay(instanceId); render(); }
  };
  iframe.srcdoc = html.replace(/(?:\.\/|\/)?assets\/([a-f0-9]{64})\.(?:png|svg)/gi,
    (path, hash) => window.__PF_ASSETS__[hash.toLowerCase()] ?? path);
}
render();
"""
