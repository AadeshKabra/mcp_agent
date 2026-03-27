"""
DevProfile — GitHub portfolio audit via GitHub MCP + Playwright MCP (subprocess / npx).
"""

from __future__ import annotations

import html
import os
import shutil
import tempfile

import streamlit as st
import streamlit.components.v1 as components

from portfolio import RepoAudit, build_fix_list, capture_profile_screens_mcp, fetch_user_repos_mcp


def _score_style(score: int) -> tuple[str, str]:
    if score >= 80:
        return "#22c55e", "Good"
    if score >= 50:
        return "#eab308", "Needs work"
    return "#f43f5e", "At risk"


def _inject_css() -> None:
    st.markdown(
        """
<style>
  @import url('https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,600;0,9..40,700;1,9..40,400&family=JetBrains+Mono:wght@400;500&display=swap');
  html, body, [class*="css"]  {
    font-family: 'DM Sans', system-ui, sans-serif;
  }
  .block-container { padding-top: 1.2rem; max-width: 1280px; }
  div[data-testid="stVerticalBlock"] > div:has(> div[data-testid="stMarkdownContainer"] h1) {
    background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 45%, #0c4a6e 100%);
    border-radius: 16px;
    padding: 1.5rem 1.75rem;
    border: 1px solid rgba(148, 163, 184, 0.15);
    margin-bottom: 1rem;
  }
  .repo-card {
    border-radius: 14px;
    padding: 1rem 1.1rem;
    margin-bottom: 0.75rem;
    border: 1px solid rgba(148, 163, 184, 0.12);
    background: linear-gradient(160deg, rgba(15, 23, 42, 0.95), rgba(30, 27, 75, 0.35));
    box-shadow: 0 8px 30px rgba(0,0,0,0.25);
  }
  .repo-card h4 { margin: 0 0 0.35rem 0; font-size: 1.05rem; }
  .repo-card a { color: #7dd3fc; text-decoration: none; }
  .repo-card a:hover { text-decoration: underline; }
  .pill {
    display: inline-block;
    padding: 0.12rem 0.55rem;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.02em;
    margin-right: 0.35rem;
    margin-bottom: 0.25rem;
    background: rgba(15, 23, 42, 0.8);
    border: 1px solid rgba(148, 163, 184, 0.2);
    color: #e2e8f0;
  }
  .fix-card {
    border-left: 4px solid #38bdf8;
    background: rgba(15, 23, 42, 0.65);
    padding: 0.75rem 1rem;
    border-radius: 0 12px 12px 0;
    margin-bottom: 0.5rem;
    border: 1px solid rgba(56, 189, 248, 0.2);
  }
  .shot-caption {
    font-size: 0.85rem;
    color: #94a3b8;
    margin-top: 0.35rem;
  }
</style>
""",
        unsafe_allow_html=True,
    )


def _hero() -> None:
    st.markdown(
        """
# DevProfile
### Portfolio health from **GitHub MCP** data · recruiter view from **Playwright MCP** screenshots
"""
    )


def _repo_card_html(r: RepoAudit) -> str:
    color, label = _score_style(r.score)
    topics = " ".join(
        f'<span class="pill">{html.escape(t)}</span>' for t in (r.topics or [])[:8]
    )
    desc = html.escape(r.description or "*No description*")
    excerpt = html.escape(r.readme_excerpt or "")
    lic = r.license_spdx or "—"
    lang = r.language or "—"
    stars = r.stars
    forks = r.forks
    last = (
        r.last_commit_at.strftime("%Y-%m-%d")
        if r.last_commit_at
        else (r.pushed_at or "—")[:10]
        if r.pushed_at
        else "—"
    )
    return f"""
<div class="repo-card" style="border-left: 4px solid {color};">
  <h4 style="color:{color};">{r.name} · {r.score}/100 <span style="color:#94a3b8;font-weight:500;font-size:0.85rem;">({label})</span></h4>
  <p style="color:#cbd5e1;font-size:0.9rem;margin:0.25rem 0 0.5rem 0;">{desc}</p>
  <p style="font-size:0.8rem;color:#94a3b8;margin:0;">
    ★ {stars} · ⑂ {forks} · {lang} · license: {lic} · last activity: {last}
  </p>
  {topics}
  <details style="margin-top:0.5rem;color:#cbd5e1;font-size:0.82rem;">
    <summary style="cursor:pointer;color:#7dd3fc;">README preview</summary>
    <pre style="white-space:pre-wrap;font-family:'JetBrains Mono',monospace;background:rgba(0,0,0,0.35);padding:0.5rem;border-radius:8px;">{excerpt or "—"}</pre>
  </details>
  <p style="margin:0.5rem 0 0 0;font-size:0.75rem;">
    <a href="{r.html_url}" target="_blank" rel="noreferrer">Open on GitHub →</a>
  </p>
</div>
"""


def main() -> None:
    st.set_page_config(
        page_title="DevProfile",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    _inject_css()
    _hero()

    if "audit_repos" not in st.session_state:
        st.session_state.audit_repos = None
    if "profile_png" not in st.session_state:
        st.session_state.profile_png = None
    if "pinned_png" not in st.session_state:
        st.session_state.pinned_png = None
    if "audit_error" not in st.session_state:
        st.session_state.audit_error = None
    if "shot_error" not in st.session_state:
        st.session_state.shot_error = None

    token = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
    with st.container():
        c1, c2, c3 = st.columns((2, 1, 1))
        with c1:
            username = st.text_input(
                "GitHub username",
                value="Baka-14",
                help="Public repositories for this user are fetched via the GitHub MCP server.",
            )
        with c2:
            st.metric("GitHub token", "set" if token else "missing")
        with c3:
            run = st.button("Run portfolio audit", type="primary", use_container_width=True)

    if not token:
        st.warning(
            "Set **GITHUB_PERSONAL_ACCESS_TOKEN** in your environment (PAT with `public_repo` or classic `repo` scope for private reads)."
        )

    if run and not token:
        st.error("Cannot call GitHub MCP without `GITHUB_PERSONAL_ACCESS_TOKEN`.")
        return

    if run and token:
        st.session_state.audit_error = None
        st.session_state.shot_error = None
        with st.spinner("Calling GitHub MCP (search, README, commits)…"):
            try:
                st.session_state.audit_repos = fetch_user_repos_mcp(username.strip(), token)
            except Exception as ex:
                st.session_state.audit_repos = None
                st.session_state.audit_error = str(ex)
        with st.spinner("Calling Playwright MCP (profile + pinned screenshots)…"):
            tmp = tempfile.mkdtemp(prefix="devprofile_pw_")
            try:
                prof, pin, err = capture_profile_screens_mcp(username.strip(), tmp)
                st.session_state.profile_png = prof
                st.session_state.pinned_png = pin
                st.session_state.shot_error = err
            except Exception as ex:
                st.session_state.profile_png = None
                st.session_state.pinned_png = None
                st.session_state.shot_error = str(ex)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    repos: list[RepoAudit] | None = st.session_state.audit_repos
    err = st.session_state.audit_error

    if err:
        st.error(err)

    if repos is None:
        if not err:
            st.info("Enter a username and run the audit to load MCP data.")
        return

    if len(repos) == 0:
        st.warning("No public repositories matched this search (try another username).")
        return

    avg = sum(r.score for r in repos) / max(len(repos), 1)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Repositories", len(repos))
    m2.metric("Average health", f"{avg:.1f}")
    m3.metric("Weakest repo", min(repos, key=lambda x: x.score).name)
    m4.metric("Strongest repo", max(repos, key=lambda x: x.score).name)

    left, right = st.columns((1.05, 1), gap="large")

    with left:
        st.subheader("Repository health")
        st.caption(
            "Scores: README 20 · description 15 · topics 15 · license 10 · activity 20 · stars 10 · language 10. "
            "If stars/topics look empty, the GitHub MCP payload may omit them; we still infer language/license from files when possible."
        )
        for r in sorted(repos, key=lambda x: -x.score):
            st.markdown(_repo_card_html(r), unsafe_allow_html=True)

    with right:
        st.subheader("Recruiter view (Playwright MCP)")
        pw_err = st.session_state.shot_error
        if pw_err:
            st.warning(pw_err)
        pimg = st.session_state.profile_png
        if pimg:
            st.image(pimg, caption="Full profile page (headless Chromium)", use_container_width=True)
        else:
            st.info("No profile screenshot returned — check Playwright MCP logs (npx / browser install).")
        img2 = st.session_state.pinned_png
        if img2:
            st.image(img2, caption="Pinned repositories (element or viewport fallback)", use_container_width=True)
        else:
            st.caption("Pinned section capture was unavailable (no pinned items or selector mismatch).")

    st.divider()
    st.subheader("Prioritized fix list")
    fixes = build_fix_list(repos)
    if not fixes:
        st.success("Nothing urgent — portfolio looks strong across these checks.")
    for i, (imp, msg) in enumerate(fixes, start=1):
        st.markdown(
            f'<div class="fix-card"><strong>{i}.</strong> Impact ~{imp} pts — {msg}</div>',
            unsafe_allow_html=True,
        )

    with st.expander("Raw scoring breakdown (per repo)"):
        for r in repos:
            st.write(f"**{r.name}** — {r.score}/100", r.breakdown)


if __name__ == "__main__":
    main()
