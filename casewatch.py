"""OSINT Casewatch. Usage: python casewatch.py discover|publish|email|close|build"""
import datetime as dt, html, json, os, re, sys, urllib.parse, urllib.request

CFG = json.load(open("config.json"))
DATA = "data/tools.json"
BOT = "github-actions[bot]"

def http(method, url, body=None, headers=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"User-Agent": "casewatch", "Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None

def gh(method, path, body=None):
    return http(method, "https://api.github.com" + path, body,
                {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json"})

def load(): return json.load(open(DATA))
def save(items): json.dump(items, open(DATA, "w"), indent=1)

def clean(text, limit=600):
    """Flatten untrusted text so it cannot add fields, mentions, links or email template tags."""
    text = " ".join(str(text or "").split())
    text = re.sub(r"[{}<>\[\]`]", "", text)
    return text.replace("@", "@​")[:limit]

def field(body, name):
    m = re.search(rf"^{name}:[ \t]*(.*)$", body or "", re.M)
    return m.group(1).strip() if m else ""

def candidate_issues():
    page, out = 1, []
    while True:
        batch = gh("GET", f"/repos/{os.environ['GITHUB_REPOSITORY']}/issues?labels=candidate&state=all&per_page=100&page={page}")
        out += batch
        if len(batch) < 100: return out
        page += 1

def find_candidates():
    since = (dt.date.today() - dt.timedelta(days=CFG["lookback_days"])).isoformat()
    for repo in CFG["watch_releases"]:
        try:
            for r in gh("GET", f"/repos/{repo}/releases?per_page=3"):
                day = (r.get("published_at") or "")[:10]
                if day >= since and not r["draft"] and not r["prerelease"]:
                    yield dict(name=f"{repo.split('/')[1]} {r['tag_name']}", url=r["html_url"], date=day,
                               label="Released", summary="New release of a watched tool.")
        except Exception as e:
            print(f"::warning::releases failed for {repo}: {e}")
    for q in CFG["search_queries"]:
        try:
            query = urllib.parse.quote(f"{q} created:>={since} stars:>={CFG['min_stars']}")
            for r in gh("GET", f"/search/repositories?q={query}&sort=stars&per_page=10")["items"]:
                yield dict(name=r["name"], url=r["html_url"], date=r["created_at"][:10],
                           label="Repository created", summary=r.get("description") or "")
        except Exception as e:
            print(f"::warning::search failed for {q}: {e}")

def discover():
    known = {t["url"] for t in load()} | {field(i["body"], "Link") for i in candidate_issues()}
    made = 0
    for c in find_candidates():
        if made >= CFG["max_new_per_run"]: break
        text = (c["name"] + " " + c["summary"]).lower()
        if c["url"] in known or any(w in text for w in CFG["block_words"]): continue
        body = "\n".join([
            f"Name: {clean(c['name'], 120)}", f"Link: {c['url']}", f"Date: {c['date']}", f"DateLabel: {c['label']}",
            "Price: Free", "Category: Uncategorized", "Live: No",
            f"Description: [edit me] {clean(c['summary'])}", "",
            "---", "Review the tool, its licence and its lawful use. Edit the lines above (keep each on one line),",
            "then add the label `approved`. To reject, close this issue."])
        gh("POST", f"/repos/{os.environ['GITHUB_REPOSITORY']}/issues",
           {"title": "Review: " + clean(c["name"], 120), "body": body, "labels": ["candidate"]})
        known.add(c["url"]); made += 1
    print(f"opened {made} review issue(s)")

def approved():
    for i in candidate_issues():
        labels = {l["name"] for l in i["labels"]}
        # Only maintainers can add labels; also require that the bot wrote the issue.
        if i["state"] == "open" and "approved" in labels and i["user"]["login"] == BOT:
            yield i

def publish():
    items = load(); known = {t["url"] for t in items}
    for i in approved():
        b = i["body"]; url = field(b, "Link"); desc = field(b, "Description")
        if url in known: continue
        if not url.startswith("https://") or not desc or "[edit me]" in desc:
            print(f"::warning::issue #{i['number']} not published: write the description and keep an https link")
            continue
        items.append(dict(section="tool", name=field(b, "Name"), url=url, date=field(b, "Date"),
                          dateLabel=field(b, "DateLabel"), pricing=field(b, "Price"), category=field(b, "Category"),
                          live="Yes" if field(b, "Live").lower() == "yes" else "", summary=desc,
                          basis="Reviewed by maintainer", emailed=False))
        known.add(url); print("published", url)
    save(items)

def close():
    known = {t["url"] for t in load()}
    for i in approved():
        if field(i["body"], "Link") in known:
            gh("PATCH", f"/repos/{os.environ['GITHUB_REPOSITORY']}/issues/{i['number']}", {"state": "closed"})

def email():
    items = load(); new = [t for t in items if not t.get("emailed")]
    key = os.environ.get("BUTTONDOWN_API_KEY")
    if not new: return print("nothing to email")
    if not key: return print("::warning::BUTTONDOWN_API_KEY is not set; email skipped")
    send = CFG["email_mode"] == "send"
    parts = [f"## {clean(t['name'], 120)}\n\n{clean(t['pricing'], 20)} | {clean(t['category'], 60)}\n\n"
             f"{clean(t['summary'], 900)}\n\n{t['url'].split()[0]}" for t in new]
    parts.append("A listing is not an endorsement. Confirm legal authority, agency policy and platform terms before use.")
    headers = {"Authorization": "Token " + key}
    if send: headers["X-Buttondown-Live-Dangerously"] = "true"
    subject = f"Casewatch: {clean(new[0]['name'], 80)}" + (f" and {len(new) - 1} more" if len(new) > 1 else "")
    http("POST", "https://api.buttondown.com/v1/emails",
         {"subject": subject, "body": "\n\n".join(parts), "status": "about_to_send" if send else "draft"}, headers)
    for t in new: t["emailed"] = True
    save(items); print(("sent" if send else "drafted"), len(new), "tool(s)")

def focus(t):
    """phone / social tags, from the category, plus a few tools whose category does not say so."""
    c = (t.get("category") or "").lower(); n = t.get("name") or ""; tags = []
    if t.get("section") != "tool": return ""
    if "phone" in c or n == "Whooster": tags.append("phone")
    if any(w in c for w in ("social", "telegram", "username")) or n in ("ShadowDragon Horizon Monitor", "PenLink Tangles", "Fivecast ONYX"):
        tags.append("social")
    return " ".join(tags)

def build():
    e = lambda v: html.escape(str(v or ""), quote=True)
    rows, seen = [], set()
    for t in sorted(load(), key=lambda t: t.get("date") or "", reverse=True):
        key = str(t.get("name", "")).strip().lower()
        if t.get("section") == "case":
            continue  # investigations are not shown
        if key in seen:
            continue  # show each tool once, even if it was pasted twice
        seen.add(key)
        link = f'<a href="{e(t["url"])}" rel="noopener noreferrer">Open source page</a>' if str(t.get("url", "")).startswith("https://") else ""
        live = "<span>Live collection</span>" if t.get("live") == "Yes" else ""
        rows.append(f'<li data-section="{e(t["section"])}" data-live="{e(t.get("live"))}" data-focus="{focus(t)}"><div class="when">{e(t.get("dateLabel") or "Established")}<br>{e(t.get("date"))}</div>'
                    f'<div><h2>{e(t["name"])}</h2><div class="tags"><span class="{e(t.get("pricing"))}">{e(t.get("pricing"))}</span>{live}'
                    f'<span class="muted">{e(t.get("category"))}</span><span class="muted">{e(t.get("basis"))}</span></div><p>{e(t["summary"])}</p>{link}</div></li>')
    user = CFG["buttondown_username"].strip()
    if CFG["signup"] == "open" and user:
        signup = (f'<form class="row" style="display:flex" method="post" action="https://buttondown.com/api/emails/embed-subscribe/{e(urllib.parse.quote(user))}">'
                  '<label>Your email address<input type="email" name="email" required></label>'
                  '<input type="hidden" name="embed" value="1"><button class="primary">Subscribe</button></form>')
    else:
        signup = f'<p>Email alerts are by invitation. Ask {e(CFG["contact"])} to add you.</p>'
    css = open("style.css").read()
    views = [("about", "About"), ("", "All"), ("focus", "Phone and social"), ("phone", "Phone"), ("social", "Social media"),
             ("live", "Live collection"), ("tool", "Tools"), ("legal", "Legal"), ("subscribe", "Subscribe")]
    buttons = "".join(f'<button type="button" data-view="{v}">{label}</button>' for v, label in views)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OSINT Casewatch</title><style>{css}</style></head><body><main>
<header style="position:relative;min-height:clamp(76px,18vw,160px)"><svg viewBox="0 0 64 64" role="img" aria-label="Casewatch logo" style="position:absolute;top:0;right:0;width:clamp(76px,18vw,160px);height:auto;color:var(--fg);pointer-events:none;user-select:none" fill="none" stroke="currentColor" stroke-linecap="round"><circle cx="27" cy="27" r="23" stroke-width="3.5"/><circle cx="27" cy="27" r="18.5" stroke-width="1"/><path d="M44 44 59 59" stroke-width="7"/><circle cx="27" cy="35" r="2.5" fill="currentColor" stroke="none"/><path d="M21.5 29.5a8 8 0 0 1 11 0M17.5 24.5a14 14 0 0 1 19 0M14.5 19.5a19 19 0 0 1 8-5" stroke-width="2.5"/></svg><h1 style="padding-right:clamp(88px,20vw,180px)">OSINT Casewatch</h1><p style="padding-right:clamp(88px,20vw,180px)">Phone tracking and social media collection tools for law enforcement, with related legal developments.</p>
<p class="muted" style="padding-right:clamp(0px,20vw,180px)">A listing is not an endorsement. Confirm legal authority, agency policy, platform terms, data handling and accuracy before use.</p></header>
<div class="row" role="group" aria-label="View">{buttons}</div>
<section id="about" style="margin-top:24px" hidden><h2>About OSINT Casewatch</h2>
<p>OSINT Casewatch is a directory of phone tracking, phone lookup and social media collection tools that may support law enforcement investigations. It also follows legal developments that affect how those tools can be used.</p>
<h2 style="margin-top:18px">How it helps</h2>
<p>Finding the right tool can take hours of searching across vendor sites, code repositories and news. Casewatch puts them in one place so you can:</p>
<ul><li style="display:list-item;padding:0;border:0">Browse by need: phone, social media or live collection</li>
<li style="display:list-item;padding:0;border:0">See which options are free, freemium or paid</li>
<li style="display:list-item;padding:0;border:0">Search by name, category or description</li>
<li style="display:list-item;padding:0;border:0">See where information comes from, with source labels and links</li>
<li style="display:list-item;padding:0;border:0">{"Get email updates about new tools" if CFG["signup"] == "open" else "Get email updates about new tools, by invitation"}</li></ul>
<p>Whether you are at a large agency or a small department with a limited budget, the goal is to make OSINT tools easier to discover and evaluate.</p>
<h2 style="margin-top:18px">Please note</h2>
<p>Casewatch is independently run and is not an official government or law enforcement website. A listing is not an endorsement, and not every entry has been tested or verified. Some tools are limited to vetted or authorized users. Before using any tool, confirm your legal authority, agency policy, platform terms and the accuracy of results.</p></section>
<section id="subscribe" style="margin-top:24px" hidden><h2>Get new tools by email</h2>{signup}</section>
<div id="list-area">
<div class="row" style="margin-top:8px"><input id="q" type="search" placeholder="Search name, category or description" aria-label="Search"></div>
<p id="count" class="muted"></p><ol>{''.join(rows)}</ol></div></main>
<script>
const btns=[...document.querySelectorAll("button[data-view]")],q=document.getElementById("q"),li=[...document.querySelectorAll("ol li")];
let view="focus";
function f(){{const s=view==="subscribe",a=view==="about";document.getElementById("subscribe").hidden=!s;document.getElementById("about").hidden=!a;document.getElementById("list-area").hidden=s||a;let n=0;for(const x of li){{const d=x.dataset;const inView=!view||(view==="focus"?d.focus!=="":view==="phone"||view==="social"?d.focus.includes(view):view==="live"?d.live==="Yes":d.section===view);const ok=inView&&x.textContent.toLowerCase().includes(q.value.toLowerCase());x.hidden=!ok;if(ok)n++}}
for(const b of btns)b.setAttribute("aria-pressed",b.dataset.view===view);document.getElementById("count").textContent=n+" of "+li.length+" entries, newest first"}}
for(const b of btns)b.onclick=()=>{{view=b.dataset.view;f()}};q.oninput=f;f();
</script></body></html>"""
    os.makedirs("site", exist_ok=True)
    open("site/index.html", "w").write(page)
    print("built", len(rows), "entries")

if __name__ == "__main__":
    {"discover": discover, "publish": publish, "email": email, "close": close, "build": build}[sys.argv[1]]()
