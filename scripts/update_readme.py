#!/usr/bin/env python3
"""Refresh the auto-generated sections of README.md.

Fills three blocks between HTML comment markers:
  <!-- PROJECTS:START -->      ... <!-- PROJECTS:END -->       repos you own
  <!-- CONTRIBUTIONS:START --> ... <!-- CONTRIBUTIONS:END -->  other people's repos you got PRs merged into
  <!-- RECENT_PRS:START -->    ... <!-- RECENT_PRS:END -->     your latest merged PRs anywhere

Only the Python standard library is used. Set GITHUB_TOKEN for a higher rate limit
(GitHub Actions provides one automatically).

Usage:  python scripts/update_readme.py [username]
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# ---- settings you can tweak ---------------------------------------------------
MAX_PROJECTS = 6          # owned repos to show
MAX_CONTRIBUTIONS = 10    # external repos to show
MAX_RECENT_PRS = 5        # recent merged PRs to show
SKIP_REPOS = {"skills-introduction-to-github", "skills-introduction-to-git"}
# -------------------------------------------------------------------------------

API = "https://api.github.com"
TOKEN = os.environ.get("GITHUB_TOKEN")
README = os.path.join(os.path.dirname(__file__), "..", "README.md")


def get(path, **params):
    url = f"{API}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-readme-updater",
        **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}),
    })
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)


def esc(text):
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def owned_projects(user):
    repos = get(f"/users/{user}/repos", type="owner", sort="pushed", per_page=100)
    repos = [r for r in repos
             if not r["fork"] and not r["archived"]
             and r["name"].lower() != user.lower()          # the profile repo itself
             and r["name"] not in SKIP_REPOS]
    # most-starred first, then most recently pushed
    repos.sort(key=lambda r: (r["stargazers_count"], r["pushed_at"]), reverse=True)
    return repos[:MAX_PROJECTS]


def merged_external_prs(user):
    """Your merged PRs in repos you don't own (newest first)."""
    q = f"author:{user} type:pr is:merged -user:{user}"
    items = []
    for page in (1, 2, 3):
        data = get("/search/issues", q=q, sort="updated", order="desc", per_page=100, page=page)
        items += data["items"]
        if len(items) >= data["total_count"] or not data["items"]:
            break
    return items


def external_commits(user):
    """Your commits on the default branch of public repos you don't own, with or without a PR."""
    q = f"author:{user} -user:{user}"
    items = []
    for page in range(1, 11):
        data = get("/search/commits", q=q, sort="author-date", order="desc", per_page=100, page=page)
        items += data["items"]
        if len(items) >= data["total_count"] or not data["items"]:
            break
    return items


def render_projects(repos, user):
    if not repos:
        return "_No public projects yet — stay tuned!_"
    rows = ["| Project | Description | Lang |", "|---|---|---|"]
    for r in repos:
        rows.append(f"| [**{r['name']}**]({r['html_url']}) | {esc(r['description']) or '—'} "
                    f"| {r['language'] or '—'} |")
    rows.append(f"\n<sub>[See all repositories →](https://github.com/{user}?tab=repositories)</sub>")
    return "\n".join(rows)


def render_contributions(prs, commits, user):
    if not prs and not commits:
        return "_No merged contributions to other repos yet — first PR coming soon!_"
    by_repo = {}
    for pr in prs:
        full = pr["repository_url"].split("/repos/", 1)[1]
        by_repo.setdefault(full, []).append(pr)
    commits_by_repo = {}
    for c in commits:
        commits_by_repo.setdefault(c["repository"]["full_name"], []).append(c)
    names = set(by_repo) | set(commits_by_repo)
    ranked = sorted(names, key=lambda n: (-len(commits_by_repo.get(n, [])), -len(by_repo.get(n, [])), n.lower()))
    rows = ["| Repository | Commits | Merged PRs | Latest |", "|---|---|---|---|"]
    for full in ranked[:MAX_CONTRIBUTIONS]:
        items = by_repo.get(full, [])
        mine = commits_by_repo.get(full, [])
        if mine:
            title, url = mine[0]["commit"]["message"].split("\n", 1)[0], mine[0]["html_url"]
        else:
            last = max(items, key=lambda p: p["closed_at"])
            title, url = last["title"], last["html_url"]
        commits_link = f"https://github.com/{full}/commits?author={user}"
        owner = full.split("/")[0]
        prs_link = (f"https://github.com/{full}/pulls?q=" +
                    urllib.parse.quote(f"is:pr is:merged author:{user}"))
        rows.append(f"| <img src=\"https://github.com/{owner}.png?size=20\" width=\"20\"/> "
                    f"[**{full}**](https://github.com/{full}) "
                    f"| {f'[{len(mine)}]({commits_link})' if mine else '—'} "
                    f"| {f'[{len(items)}]({prs_link})' if items else '—'} "
                    f"| [{esc(title[:60])}]({url}) |")
    return "\n".join(rows)


def render_recent(prs):
    if not prs:
        return "_Nothing here yet._"
    lines = []
    for pr in sorted(prs, key=lambda p: p["closed_at"], reverse=True)[:MAX_RECENT_PRS]:
        full = pr["repository_url"].split("/repos/", 1)[1]
        day = pr["closed_at"][:10]
        lines.append(f"- 🔵 [{esc(pr['title'])}]({pr['html_url']}) in **{full}** · `{day}`")
    return "\n".join(lines)


def replace_block(text, name, content):
    pattern = re.compile(rf"(<!-- {name}:START -->)(.*?)(<!-- {name}:END -->)", re.S)
    if not pattern.search(text):
        print(f"warning: markers for {name} not found in README.md", file=sys.stderr)
        return text
    return pattern.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", text)


def main():
    user = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GITHUB_REPOSITORY_OWNER"))
    if not user:
        sys.exit("usage: update_readme.py <github-username>")

    projects = owned_projects(user)
    prs = merged_external_prs(user)
    commits = external_commits(user)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    with open(README, encoding="utf-8") as f:
        text = f.read()
    text = replace_block(text, "PROJECTS", render_projects(projects, user))
    text = replace_block(text, "CONTRIBUTIONS", render_contributions(prs, commits, user))
    text = replace_block(text, "RECENT_PRS", render_recent(prs))
    text = replace_block(text, "UPDATED", f"<sub>🤖 Auto-updated {stamp}</sub>")
    with open(README, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"{user}: {len(projects)} projects, {len(prs)} merged external PRs")


if __name__ == "__main__":
    main()
