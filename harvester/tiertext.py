"""Print the tier text a profile gives the model, at the working tree or at a git ref.

    python -m harvester tier-text                     # the working tree
    python -m harvester tier-text --ref origin/main   # as committed at a ref
    python -m harvester tier-text --ref HEAD --full   # the whole system prompt

For labelling sessions: it prints what the model is told (T1/T2/T3 criteria and the prompt
version), without needing a server, a database or a GPU.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from string import Template

import yaml

from harvester.config import ProfileConfig, _interpolate_env
from harvester.enrich.prompts import _DEFAULT_SYSTEM_PROMPT, _build_niche_block


def _git_show(ref: str, path: str, repo: Path) -> str:
    out = subprocess.run(
        ["git", "show", f"{ref}:{path.replace(chr(92), '/')}"],
        cwd=repo, capture_output=True, check=False,
    )
    if out.returncode != 0:
        raise FileNotFoundError(f"{path} not found at git ref {ref!r}: {out.stderr.decode(errors='replace').strip()}")
    return out.stdout.decode("utf-8-sig")


def _repo_relative(profile: str, repo: Path) -> str:
    p = Path(profile)
    return str(p.resolve().relative_to(repo.resolve())) if p.is_absolute() else str(p)


def load_at_ref(profile: str, ref: str, repo: Path | None = None) -> tuple[ProfileConfig, str, str]:
    """(profile config, prompt template text, prompt version) as committed at `ref`."""
    repo = repo or Path.cwd()
    yaml_text = _git_show(ref, _repo_relative(profile, repo), repo)
    data = yaml.safe_load(_interpolate_env(yaml_text))
    cfg = ProfileConfig.model_validate(data)
    try:
        template = _git_show(ref, cfg.prompts.enrichment, repo)
    except FileNotFoundError:
        template = _DEFAULT_SYSTEM_PROMPT
    try:
        src = _git_show(ref, "harvester/enrich/prompts.py", repo)
        m = re.search(r'^PROMPT_VERSION\s*=\s*"([^"]+)"', src, re.MULTILINE)
        version = m.group(1) if m else "unknown"
    except FileNotFoundError:
        version = "unknown"
    return cfg, template, version


def render_system_prompt(cfg: ProfileConfig, template: str) -> str:
    """The same substitution as harvester.enrich.prompts.build_system_prompt, for any template."""
    return Template(template).safe_substitute(
        watch_topics=", ".join(cfg.watch_topics),
        sentiment_target=cfg.sentiment_target,
        tier1_criteria=cfg.tiers.T1.strip(),
        tier2_criteria=cfg.tiers.T2.strip(),
        tier3_criteria=cfg.tiers.T3.strip(),
        niche_block=_build_niche_block(cfg),
        t1_daily_cap=str(cfg.t1_daily_cap),
    )


def tier_text(cfg: ProfileConfig, template: str, version: str, ref: str | None, full: bool = False) -> str:
    where = f"git ref {ref}" if ref else "working tree"
    head = f"# Prompt {version} ({where})\n"
    if full:
        return head + "\n" + render_system_prompt(cfg, template) + "\n"
    return (
        head
        + "\n## T1 (critical)\n" + cfg.tiers.T1.strip()
        + "\n\n## T2 (notable)\n" + cfg.tiers.T2.strip()
        + "\n\n## T3 (background)\n" + cfg.tiers.T3.strip() + "\n"
    )


def run_tier_text(profile: str, ref: str | None, full: bool = False) -> None:
    import sys

    if ref:
        cfg, template, version = load_at_ref(profile, ref)
    else:
        from harvester.config import load_profile
        from harvester.enrich.prompts import PROMPT_VERSION, _read_template

        cfg = load_profile(profile)
        template, version = _read_template(cfg), PROMPT_VERSION
    text = tier_text(cfg, template, version, ref, full)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stdout.write(text)


__all__ = ["load_at_ref", "render_system_prompt", "run_tier_text", "tier_text"]
