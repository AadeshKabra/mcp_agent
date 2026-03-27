"""GitHub portfolio data via @modelcontextprotocol/server-github (MCP subprocess only)."""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from mcp_client import MCPStdioClient


def _npx_github() -> list[str]:
    return [
        "cmd",
        "/c",
        "npx",
        "-y",
        "@modelcontextprotocol/server-github",
    ]


def _tool_text(result: dict[str, Any]) -> str:
    parts: list[str] = []
    for block in result.get("content", []):
        if block.get("type") == "text":
            parts.append(block.get("text") or "")
    return "\n".join(parts).strip()


def _tool_error(result: dict[str, Any]) -> str | None:
    if result.get("isError"):
        return _tool_text(result) or "Tool error"
    return None


def _parse_json_block(text: str) -> Any:
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fence = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
    for m in fence.finditer(text):
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    return None


@dataclass
class RepoAudit:
    name: str
    full_name: str
    description: str | None
    readme_excerpt: str | None
    topics: list[str]
    language: str | None
    stars: int
    forks: int
    last_commit_at: datetime | None
    license_spdx: str | None
    has_readme_body: bool
    default_branch: str
    html_url: str
    pushed_at: str | None
    score: int = 0
    breakdown: dict[str, bool | int] = field(default_factory=dict)


def _days_ago_utc(dt: datetime) -> float:
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - dt).total_seconds() / 86400.0


def _infer_language_from_root(files: list[dict[str, Any]]) -> str | None:
    names = {f.get("name", "").lower() for f in files if isinstance(f, dict)}
    if "package.json" in names or "pnpm-lock.yaml" in names or "yarn.lock" in names:
        return "JavaScript"
    if "tsconfig.json" in names:
        return "TypeScript"
    if "requirements.txt" in names or "pyproject.toml" in names or "setup.py" in names:
        return "Python"
    if "cargo.toml" in names:
        return "Rust"
    if "go.mod" in names:
        return "Go"
    if "pom.xml" in names or "build.gradle" in names:
        return "Java"
    if "gemfile" in names:
        return "Ruby"
    if any(n.endswith(".csproj") for n in names):
        return "C#"
    if "composer.json" in names:
        return "PHP"
    return None


def _license_from_root(files: list[dict[str, Any]]) -> str | None:
    lic_names = (
        "license",
        "license.md",
        "license.txt",
        "licence",
        "licence.md",
        "copying",
        "copying.md",
    )
    names = {f.get("name", "").lower() for f in files if isinstance(f, dict)}
    for ln in lic_names:
        if ln in names:
            return ln.upper()
    return None


def _score_repo(
    r: RepoAudit,
) -> tuple[int, dict[str, bool | int]]:
    pts = 0
    br: dict[str, bool | int] = {}
    if r.has_readme_body:
        pts += 20
        br["readme"] = True
    else:
        br["readme"] = False
    if r.description and r.description.strip():
        pts += 15
        br["description"] = True
    else:
        br["description"] = False
    if r.topics and len(r.topics) > 0:
        pts += 15
        br["topics"] = True
    else:
        br["topics"] = False
    if r.license_spdx:
        pts += 10
        br["license"] = True
    else:
        br["license"] = False
    active = False
    if r.last_commit_at is not None and _days_ago_utc(r.last_commit_at) <= 90:
        active = True
    elif r.pushed_at:
        try:
            p = datetime.fromisoformat(r.pushed_at.replace("Z", "+00:00"))
            if _days_ago_utc(p) <= 90:
                active = True
        except ValueError:
            pass
    if active:
        pts += 20
        br["recent_activity"] = True
    else:
        br["recent_activity"] = False
    if r.stars > 0:
        pts += 10
        br["stars"] = True
    else:
        br["stars"] = False
    if r.language:
        pts += 10
        br["language"] = True
    else:
        br["language"] = False
    br["total"] = pts
    return pts, br


def fetch_user_repos_mcp(username: str, token: str) -> list[RepoAudit]:
    env = os.environ.copy()
    env["GITHUB_PERSONAL_ACCESS_TOKEN"] = token

    with MCPStdioClient(_npx_github(), env=env) as gh:
        gh.initialize()
        items: list[dict[str, Any]] = []
        page = 1
        total = None
        while True:
            res = gh.call_tool(
                "search_repositories",
                {"query": f"user:{username}", "page": page, "perPage": 100},
            )
            err = _tool_error(res)
            if err:
                raise RuntimeError(err)
            raw = _tool_text(res)
            data = _parse_json_block(raw)
            if not isinstance(data, dict):
                raise RuntimeError("Could not parse search_repositories response")
            batch = data.get("items") or []
            if total is None:
                total = int(data.get("total_count") or 0)
            items.extend(batch)
            if len(batch) < 100 or len(items) >= total or not batch:
                break
            page += 1
            if page > 20:
                break

        audits: list[RepoAudit] = []
        for it in items:
            name = it.get("name") or ""
            full_name = it.get("full_name") or f"{username}/{name}"
            owner = (it.get("owner") or {}).get("login") or username
            desc = it.get("description")
            if isinstance(desc, str) and not desc.strip():
                desc = None
            stars = int(it.get("stargazers_count") or 0)
            forks = int(it.get("forks") or it.get("forks_count") or 0)
            lang = it.get("language")
            topics = list(it.get("topics") or [])
            lic = (it.get("license") or {}).get("spdx_id") if isinstance(it.get("license"), dict) else None
            if lic == "NOASSERTION":
                lic = None
            default_branch = it.get("default_branch") or "main"
            html_url = it.get("html_url") or f"https://github.com/{full_name}"
            pushed_at = it.get("pushed_at")

            readme_body = ""
            has_readme = False
            for path in ("README.md", "readme.md", "README.rst", "README.adoc", "Readme.md"):
                try:
                    fr = gh.call_tool(
                        "get_file_contents",
                        {"owner": owner, "repo": name, "path": path, "branch": default_branch},
                    )
                    if _tool_error(fr):
                        continue
                    txt = _tool_text(fr)
                    parsed = _parse_json_block(txt)
                    if isinstance(parsed, dict) and parsed.get("content"):
                        readme_body = str(parsed.get("content") or "")
                        has_readme = len(readme_body.strip()) > 20
                        break
                except RuntimeError:
                    continue

            last_commit_at: datetime | None = None
            try:
                cr = gh.call_tool(
                    "list_commits",
                    {
                        "owner": owner,
                        "repo": name,
                        "page": 1,
                        "perPage": 1,
                        "sha": default_branch,
                    },
                )
                if not _tool_error(cr):
                    ctext = _tool_text(cr)
                    commits = _parse_json_block(ctext)
                    if isinstance(commits, list) and commits:
                        c0 = commits[0]
                        dstr = (
                            (c0.get("commit") or {})
                            .get("committer", {})
                            .get("date")
                            or (c0.get("commit") or {}).get("author", {}).get("date")
                        )
                        if dstr:
                            last_commit_at = datetime.fromisoformat(
                                str(dstr).replace("Z", "+00:00")
                            )
            except RuntimeError:
                pass

            if not lic:
                for lpath in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "Licence.md"):
                    try:
                        lf = gh.call_tool(
                            "get_file_contents",
                            {"owner": owner, "repo": name, "path": lpath, "branch": default_branch},
                        )
                        if not _tool_error(lf):
                            lic = "SPDX-UNSPECIFIED"
                            break
                    except RuntimeError:
                        continue

            if not lang or not lic:
                try:
                    root = gh.call_tool(
                        "get_file_contents",
                        {"owner": owner, "repo": name, "path": ""},
                    )
                    if not _tool_error(root):
                        rtxt = _tool_text(root)
                        parsed = _parse_json_block(rtxt)
                        if isinstance(parsed, list):
                            if not lic:
                                lf = _license_from_root(parsed)
                                if lf:
                                    lic = lf
                            if not lang:
                                lang = _infer_language_from_root(parsed)
                except RuntimeError:
                    pass

            audit = RepoAudit(
                name=name,
                full_name=full_name,
                description=desc,
                readme_excerpt=readme_body[:280] + ("…" if len(readme_body) > 280 else "")
                if readme_body
                else None,
                topics=topics,
                language=lang,
                stars=stars,
                forks=forks,
                last_commit_at=last_commit_at,
                license_spdx=lic,
                has_readme_body=has_readme,
                default_branch=default_branch,
                html_url=html_url,
                pushed_at=pushed_at,
            )
            sc, br = _score_repo(audit)
            audit.score = sc
            audit.breakdown = br
            audits.append(audit)

        return audits


def build_fix_list(repos: list[RepoAudit]) -> list[tuple[int, str]]:
    suggestions: list[tuple[int, str]] = []
    for r in repos:
        if not r.breakdown.get("readme"):
            suggestions.append((20, f"Add a substantive README to **{r.name}** (+20 pts)."))
        if not r.breakdown.get("description"):
            suggestions.append((15, f"Add a one-line repo description on **{r.name}** (+15 pts)."))
        if not r.breakdown.get("topics"):
            suggestions.append((15, f"Tag **{r.name}** with GitHub topics (+15 pts)."))
        if not r.breakdown.get("license"):
            suggestions.append((10, f"Add an open-source license to **{r.name}** (+10 pts)."))
        if not r.breakdown.get("recent_activity"):
            suggestions.append((20, f"Ship a commit to **{r.name}** within 90 days (+20 pts)."))
        if not r.breakdown.get("stars"):
            suggestions.append((10, f"Grow visibility on **{r.name}** (stars & shares) (+10 pts)."))
        if not r.breakdown.get("language"):
            suggestions.append((10, f"Make the primary stack obvious on **{r.name}** (+10 pts)."))

    suggestions.sort(key=lambda x: -x[0])
    seen: set[str] = set()
    out: list[tuple[int, str]] = []
    for imp, msg in suggestions:
        if msg in seen:
            continue
        seen.add(msg)
        out.append((imp, msg))
        if len(out) >= 5:
            break
    return out


def extract_mcp_images(result: dict[str, Any]) -> list[bytes]:
    out: list[bytes] = []
    for block in result.get("content", []):
        if block.get("type") == "image" and block.get("data"):
            try:
                out.append(base64.b64decode(block["data"]))
            except Exception:
                continue
    return out


def _result_file_links(text: str) -> list[str]:
    links = re.findall(r"- \[[^\]]+\]\(([^)]+)\)", text)
    return links


def _extract_snapshot_block(full_text: str) -> str:
    if "### Snapshot" in full_text:
        chunk = full_text.split("### Snapshot", 1)[-1]
        if "###" in chunk:
            chunk = chunk.split("###", 1)[0]
        return chunk
    return full_text


def _find_pinned_ref(snapshot_section: str) -> str | None:
    for line in snapshot_section.splitlines():
        if "pinned" in line.lower() and "[ref=" in line:
            m = re.search(r"\[ref=([^\]]+)\]", line)
            if m:
                return m.group(1)
    for line in snapshot_section.splitlines():
        if "pinned" in line.lower():
            m = re.search(r"\[ref=([^\]]+)\]", line)
            if m:
                return m.group(1)
    return None


def _load_png_fallback(output_dir: str, basename: str) -> bytes | None:
    p = Path(output_dir) / basename
    if p.is_file():
        return p.read_bytes()
    return None


def capture_profile_screens_mcp(username: str, output_dir: str) -> tuple[bytes | None, bytes | None, str | None]:
    """Returns (profile_png, pinned_png, error_message). Uses Playwright MCP only."""
    args = [
        "cmd",
        "/c",
        "npx",
        "-y",
        "@playwright/mcp@latest",
        "--headless",
        "--output-dir",
        output_dir,
        "--allowed-hosts",
        "*",
        "--timeout-navigation",
        "90000",
    ]
    profile_bin: bytes | None = None
    pinned_bin: bytes | None = None
    err: str | None = None
    url = f"https://github.com/{username}"

    try:
        with MCPStdioClient(args, env=os.environ.copy()) as pw:
            pw.initialize()
            nav = pw.call_tool("browser_navigate", {"url": url})
            e = _tool_error(nav)
            if e:
                return None, None, e

            nav_text = _tool_text(nav)
            snapshot_section = _extract_snapshot_block(nav_text)
            ref = _find_pinned_ref(snapshot_section)

            shot1 = pw.call_tool(
                "browser_take_screenshot",
                {"fullPage": True, "filename": "devprofile_full.png", "type": "png"},
            )
            e1 = _tool_error(shot1)
            if e1:
                err = e1
            imgs = extract_mcp_images(shot1)
            if imgs:
                profile_bin = imgs[0]
            if profile_bin is None:
                profile_bin = _load_png_fallback(output_dir, "devprofile_full.png")

            if ref:
                shot2 = pw.call_tool(
                    "browser_take_screenshot",
                    {
                        "element": "Pinned repositories section",
                        "ref": ref,
                        "filename": "devprofile_pinned.png",
                        "type": "png",
                    },
                )
                if not _tool_error(shot2):
                    imgs2 = extract_mcp_images(shot2)
                    if imgs2:
                        pinned_bin = imgs2[0]
                if pinned_bin is None:
                    pinned_bin = _load_png_fallback(output_dir, "devprofile_pinned.png")

            if pinned_bin is None:
                pw.call_tool(
                    "browser_evaluate",
                    {
                        "function": """() => {
  const s = [
    'ol.pinned-items-reorder-list',
    '.js-pinned-items-reorder-list',
    '[class*="pinned-item-list"]',
    'turbo-frame#user-profile-frame',
  ];
  for (const q of s) {
    const el = document.querySelector(q);
    if (el) { el.scrollIntoView({ block: 'center', inline: 'nearest' }); return q; }
  }
  return null;
}"""
                    },
                )
                shot3 = pw.call_tool(
                    "browser_take_screenshot",
                    {"filename": "devprofile_pinned_viewport.png", "type": "png"},
                )
                if not _tool_error(shot3):
                    imgs3 = extract_mcp_images(shot3)
                    if imgs3:
                        pinned_bin = imgs3[0]
                if pinned_bin is None:
                    pinned_bin = _load_png_fallback(output_dir, "devprofile_pinned_viewport.png")

    except Exception as ex:
        return None, None, str(ex)

    return profile_bin, pinned_bin, err
