"""skills/ 对外契约守卫：版本、文件骨架与 Agent 网关端点同步。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dramaclip.api import agent_gateway

_ROOT = Path(__file__).resolve().parents[3]
_SKILLS = _ROOT / "skills"


def _version(skill_md: Path) -> str:
    text = skill_md.read_text(encoding="utf-8")
    match = re.search(r'^  version: "([^"]+)"$', text, re.MULTILINE)
    assert match is not None, f"{skill_md} 缺 metadata.version"
    return match.group(1)


def test_every_skill_version_matches_package_version() -> None:
    project_version = json.loads((_ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    for skill_md in sorted(_SKILLS.glob("*/SKILL.md")):
        assert _version(skill_md) == project_version, (
            f"{skill_md.relative_to(_ROOT)} metadata.version 与 package.json 不一致"
        )


def test_agent_skill_documents_every_gateway_route() -> None:
    api_md = (_SKILLS / "dramaclip-agent" / "references" / "api.md").read_text(encoding="utf-8")
    routes = agent_gateway._routes(lambda: {}, None, None)
    missing = [path for path in routes if path not in api_md]
    assert missing == [], f"api.md 缺端点文档：{missing}"


def test_skill_skeletons_present() -> None:
    for relative in (
        "dramaclip-agent/SKILL.md",
        "dramaclip-agent/references/api.md",
        "dramaclip-narration/SKILL.md",
        "dramaclip-produce/SKILL.md",
    ):
        assert (_SKILLS / relative).is_file(), f"缺 {relative}"
