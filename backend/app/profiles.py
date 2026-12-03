from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.config import settings


@dataclass(frozen=True)
class ExperimentProfile:
    id: str
    name: str
    tagline: str
    theme_hint: str
    plugin_dir: Optional[Path]
    skill_markdown: str


_PROFILE_META: dict[str, tuple[str, str, str]] = {
    "clinical-dark": (
        "暗室医疗炭灰 (syngo / Ethos 风)",
        "高对比哑光炭灰、1px 精密细线、等宽数值与 Canvas 影像渲染，彻底去 AI 味",
        "clinical-dark",
    ),
    "industrial-light": (
        "工业冷灰白 (Figma 评审风)",
        "高可读浅灰白底板、克制工程蓝主色、紧凑表格与评审友好排版，零渐变发光",
        "industrial-light",
    ),
    "standard-balanced": (
        "标准企业基准 (对照组)",
        "通用中性企业级规范，用于 M3 同屏盲评 A/B 对比基准",
        "neutral",
    ),
}


def list_experiment_profiles() -> list[ExperimentProfile]:
    root = Path(settings.plugins_dir)
    out: list[ExperimentProfile] = []
    for pid, (name, tagline, theme_hint) in _PROFILE_META.items():
        pdir = root / pid
        skill_md = ""
        if pdir.is_dir():
            for sk in pdir.rglob("SKILL.md"):
                skill_md = sk.read_text(encoding="utf-8", errors="replace").strip()
                break
        out.append(
            ExperimentProfile(
                id=pid,
                name=name,
                tagline=tagline,
                theme_hint=theme_hint,
                plugin_dir=pdir if pdir.is_dir() else None,
                skill_markdown=skill_md,
            )
        )
    return out


def get_experiment_profile(profile_id: Optional[str]) -> ExperimentProfile:
    profiles = list_experiment_profiles()
    target = (profile_id or "clinical-dark").strip()
    for p in profiles:
        if p.id == target:
            return p
    return profiles[0]
