"""Skill library: discovers /creative-skills/*/SKILL.md, parses and validates them, and selects the ones a
project needs. Claude receives the selected skills' workflow and quality rules inside its planning prompt."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from app.core.config import get_settings
from app.core.errors import NotFound

REQUIRED_SECTIONS = ("Description", "Required Inputs", "Expected Outputs", "Workflow", "Tool Requirements",
                     "Provider Requirements", "Quality Standards", "Validation Rules", "Error Handling",
                     "Examples", "Test Cases", "Version Information")
FRONT = re.compile(r"^---\n(.*?)\n---\n", re.S)


@dataclass
class Skill:
    id: str
    name: str
    version: str
    path: str
    ops: list[str]
    capabilities: list[str]
    project_types: list[str]
    agents: list[str]
    inputs: list[str]
    outputs: list[str]
    sections: dict[str, str] = field(default_factory=dict)
    tests: list[dict] = field(default_factory=list)

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "version": self.version, "ops": self.ops,
                "capabilities": self.capabilities, "project_types": self.project_types, "agents": self.agents,
                "description": self.sections.get("Description", "")}

    def prompt_block(self) -> str:
        return (f"### Skill: {self.name}\nWorkflow:\n{self.sections.get('Workflow', '')}\n"
                f"Quality:\n{self.sections.get('Quality Standards', '')}\nRules:\n{self.sections.get('Validation Rules', '')}")


def parse(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    m = FRONT.match(text)
    if not m:
        raise ValueError(f"{path}: missing front matter")
    meta = yaml.safe_load(m.group(1)) or {}
    body = text[m.end():]
    sections: dict[str, str] = {}
    for part in re.split(r"^## ", body, flags=re.M)[1:]:
        head, _, rest = part.partition("\n")
        sections[head.strip()] = rest.strip()
    tests = []
    tc = sections.get("Test Cases", "")
    block = re.search(r"```yaml\n(.*?)```", tc, re.S)
    if block:
        tests = yaml.safe_load(block.group(1)) or []
    return Skill(id=meta["id"], name=meta["name"], version=str(meta.get("version", "0")), path=str(path),
                 ops=meta.get("ops") or [], capabilities=meta.get("capabilities") or [],
                 project_types=meta.get("project_types") or [], agents=meta.get("agents") or [],
                 inputs=meta.get("inputs") or [], outputs=meta.get("outputs") or [], sections=sections, tests=tests)


@lru_cache
def load_all(root: str | None = None) -> dict[str, Skill]:
    base = Path(root) if root else get_settings().skills_root
    skills = {}
    for p in sorted(base.glob("*/SKILL.md")):
        s = parse(p)
        skills[s.id] = s
    return skills


def get_skill(sid: str) -> Skill:
    s = load_all().get(sid)
    if not s:
        raise NotFound("skill")
    return s


def validate(skills: dict[str, Skill] | None = None) -> list[str]:
    """Each skill must have every section, and may only reference tools/capabilities/agents that exist."""
    from app.modules.agents.registry import BY_ID
    from app.modules.providers.base import CAPABILITIES
    from app.modules.video_processing.engine import OPS
    problems = []
    for s in (skills or load_all()).values():
        if Path(s.path).parent.name != s.id:
            problems.append(f"{s.id}: folder name differs")
        problems += [f"{s.id}: missing section {sec}" for sec in REQUIRED_SECTIONS if not s.sections.get(sec)]
        problems += [f"{s.id}: unknown op {o}" for o in s.ops if o not in OPS]
        problems += [f"{s.id}: unknown capability {c}" for c in s.capabilities if c not in CAPABILITIES]
        problems += [f"{s.id}: unknown agent {a}" for a in s.agents if a not in BY_ID]
        if not s.tests:
            problems.append(f"{s.id}: no test cases")
    return problems


def select_skills(project_type: str, agent_ids: set[str], extra: set[str] | None = None) -> list[Skill]:
    """Skills whose project type matches, or that a selected agent needs; universal ('*') skills are kept
    only when one of their agents is active, so a simple job does not load the whole library."""
    out = []
    for s in load_all().values():
        if project_type in s.project_types or (extra and s.id in extra):
            out.append(s)
        elif "*" in s.project_types and set(s.agents) & set(agent_ids):
            out.append(s)
    return out
