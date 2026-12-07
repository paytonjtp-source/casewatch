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
    """phone / social / messaging / business tags, from the category, plus a few tools whose category does not say so."""
    c = (t.get("category") or "").lower(); n = t.get("name") or ""; tags = []
    if t.get("section") != "tool": return ""  # legal guides and rules appear only under Legal
    if any(w in c for w in ("messag", "telegram", "discord")): tags.append("messaging")
    if any(w in c for w in ("corporate", "business", "sanction", "offshore", "beneficial")): tags.append("business")
    if "phone" in c or n == "Whooster": tags.append("phone")
    if any(w in c for w in ("social", "telegram", "username")) or n in ("ShadowDragon Horizon Monitor", "PenLink Tangles", "Fivecast ONYX"):
        tags.append("social")
    if any(w in c for w in ("reverse image", "image verification", "image forensics", "facial", "photo")):
        tags.append("image")
    return " ".join(tags)

def details():
    """Review notes kept apart from tools.json: last checked date, comparison facts and corrections."""
    if not os.path.exists("details.json"): return {}
    return {k.strip().lower(): v for k, v in json.load(open("details.json")).items()}

def more_tools():
    """Extra listings kept in more.json. They appear on the site but are not emailed."""
    return json.load(open("more.json")) if os.path.exists("more.json") else []

def legal_note(t):
    """A general reminder chosen from the category. A "legal" value in details.json replaces it."""
    if t.get("section") != "tool": return ""
    if t.get("legal"): return t["legal"]
    c = (t.get("category") or "").lower()
    if "facial" in c:
        return ("Facial recognition is restricted or banned in some places and may require a warrant or written policy. "
                "Treat a match as a lead to verify, never as identification or probable cause on its own.")
    if "image" in c and "satellite" not in c:
        return ("Searching or uploading a photo can send it to a third party. Do not upload images of victims, children or "
                "sensitive evidence without authorization. Check agency policy and the site's terms.")
    if "location" in c:
        return ("Location data may require a warrant. Chatrie v. United States (2026) held that getting Google Location "
                "History by geofence warrant was a Fourth Amendment search. Ask counsel how it applies to purchased data.")
    if any(w in c for w in ("corporate", "sanction", "offshore", "beneficial")):
        return ("Registry and sanctions data can be out of date or match the wrong person or company. Confirm a match "
                "against the official record before acting, and check the source's terms for agency use.")
    if "records" in c or "multi-source" in c or "phone" in c:
        return ("Confirm a permitted purpose and your agency's user agreement (DPPA and GLBA limits may apply). "
                "Do not use results for FCRA-covered decisions unless the vendor allows it. Phone subscriber records may need legal process.")
    if any(w in c for w in ("social", "telegram", "username", "monitoring", "collection")):
        return ("Check your agency's social media policy and each platform's terms. Monitoring protected speech "
                "or using covert accounts may be restricted.")
    if "capture" in c:
        return "Confirm captures meet your evidence and chain-of-custody rules."
    return "Confirm legal authority, agency policy and terms of use before relying on this tool."

def day(value):
    try:
        d = dt.date.fromisoformat(value)
        return f"{d:%b} {d.day}, {d.year}"
    except (TypeError, ValueError):
        return ""

def is_script(t):
    """Install-it-yourself code. A "script" value wins; otherwise a GitHub or GitLab link counts."""
    if "script" in t: return bool(t["script"])
    return str(t.get("url", "")).startswith(("https://github.com/", "https://gitlab.com/"))

def build():
    e = lambda v: html.escape(str(v or ""), quote=True)
    rows, seen, compare = [], set(), {"phone": [], "social": [], "image": [], "messaging": [], "business": []}
    extra = details()
    for t in sorted(load() + more_tools(), key=lambda t: t.get("date") or "", reverse=True):
        key = str(t.get("name", "")).strip().lower()
        if t.get("section") == "case":
            continue  # investigations are not shown
        if key in seen:
            continue  # show each tool once, even if it was pasted twice
        seen.add(key)
        more = extra.get(key, {})
        if more.get("hide"):
            continue
        t = {**t, **more}
        tags = t["focus"] if "focus" in t else focus(t)
        checked = day(t.get("checked"))
        legal = legal_note(t)
        legal = f'<p class="legal"><strong>Legal considerations:</strong> {e(legal)}</p>' if legal else ""
        script = is_script(t)
        for kind in [] if script else [k for k in tags.split() if k in compare]:
            name = e(t["name"])
            if str(t.get("url", "")).startswith("https://"):
                name = f'<a href="{e(t["url"])}" rel="noopener noreferrer">{name}</a>'
            compare[kind].append((str(t["name"]).lower(),
                f'<tr><th scope="row">{name}</th><td><span class="pill {e(t.get("pricing"))}">{e(t.get("pricing"))}</span><br>{e(t.get("price"))}</td>'
                f'<td>{e(t.get("collects") or t.get("category"))}</td><td>{e(t.get("access") or "Not yet reviewed")}</td>'
                f'<td>{e(t.get("basis"))}<br><span class="muted">{checked or "Not yet checked"}</span></td></tr>'))
        link = f'<a href="{e(t["url"])}" rel="noopener noreferrer">Open source page</a>' if str(t.get("url", "")).startswith("https://") else ""
        live = '<span class="live">Live collection</span>' if t.get("live") == "Yes" else ""
        rows.append(f'<li data-section="{e(t["section"])}" data-live="{e(t.get("live"))}" data-focus="{e(tags)}" data-price="{e(t.get("pricing"))}" data-script="{"Yes" if script else ""}"><div class="when">{e(t.get("dateLabel") or "Established")}<br>{e(t.get("date"))}</div>'
                    f'<div><h2>{e(t["name"])}</h2><div class="tags"><span class="pill {e(t.get("pricing"))}">{e(t.get("pricing"))}</span>{live}'
                    f'<span class="muted">{e(t.get("category"))}</span><span class="muted">{e(t.get("basis"))}</span></div><p>{e(t["summary"])}</p>{legal}{link}'
                    f'<p class="checked muted">{"Last checked " + checked if checked else "Not yet checked"}</p></div></li>')
    user = CFG["buttondown_username"].strip()
    if CFG["signup"] == "open" and user:
        signup = (f'<form class="row" style="display:flex" method="post" action="https://buttondown.com/api/emails/embed-subscribe/{e(urllib.parse.quote(user))}">'
                  '<label>Your email address<input type="email" name="email" required></label>'
                  '<input type="hidden" name="embed" value="1"><button class="primary">Subscribe</button></form>')
    else:
        signup = f'<p>Email alerts are by invitation. Ask {e(CFG["contact"])} to add you.</p>'
    tables = ""
    for kind, title in (("phone", "Phone tools"), ("social", "Social media tools"), ("image", "Photo and image tools"),
                        ("messaging", "Messaging app tools"), ("business", "Business records tools")):
        body = "".join(row for _, row in sorted(compare[kind]))
        tables += (f'<h3>{title}</h3><div class="scroll" tabindex="0"><table><thead><tr><th>Tool</th><th>Price</th><th>What it finds or collects</th>'
                   f'<th>Who can get access</th><th>Source and last check</th></tr></thead><tbody>{body}</tbody></table></div>')
    privacy = ('<h3>Your privacy</h3><ul class="plain">'
               '<li><strong>What is collected:</strong> your email address. The email service, Buttondown, may also record technical details '
               'such as your IP address and whether emails are opened or links clicked.</li>'
               '<li><strong>What it is used for:</strong> updates about tools listed on Casewatch.</li>'
               '<li><strong>How to unsubscribe:</strong> use the unsubscribe link at the bottom of any email.</li>'
               '<li><a href="https://buttondown.com/legal/privacy" rel="noopener noreferrer">Buttondown privacy policy</a></li></ul>')
    css = open("style.css").read()
    views = [("about", "About"), ("", "All"), ("focus", "Phone and social"), ("phone", "Phone"), ("social", "Social media"), ("image", "Photo search"), ("messaging", "Messaging"), ("business", "Business"),
             ("compare", "Compare"),
             ("live", "Live collection"), ("tool", "Tools"), ("script", "Install-it-yourself"), ("legal", "Legal"), ("subscribe", "Subscribe")]
    buttons = "".join(f'<button type="button" data-view="{v}">{label}</button>' for v, label in views)
    prices = "".join(f'<button type="button" class="price" data-price="{v}">{label}</button>'
                     for v, label in (("", "Any price"), ("Free", "Free"), ("Freemium", "Freemium"), ("Paid", "Paid")))
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OSINT Casewatch</title><style>{css}</style></head><body><main>
<header style="min-height:clamp(120px,22vw,200px)"><svg viewBox="0 0 64 64" role="img" aria-label="Casewatch logo" style="position:absolute;top:20px;right:20px;width:clamp(76px,18vw,160px);height:auto;color:#fff;pointer-events:none;user-select:none" fill="none" stroke="currentColor" stroke-linecap="round"><circle cx="27" cy="27" r="23" stroke-width="3.5"/><circle cx="27" cy="27" r="18.5" stroke-width="1"/><path d="M44 44 59 59" stroke-width="7"/><circle cx="27" cy="35" r="2.5" fill="currentColor" stroke="none"/><path d="M21.5 29.5a8 8 0 0 1 11 0M17.5 24.5a14 14 0 0 1 19 0M14.5 19.5a19 19 0 0 1 8-5" stroke-width="2.5"/></svg><h1 style="padding-right:clamp(88px,20vw,180px)">OSINT Casewatch</h1><p style="padding-right:clamp(88px,20vw,180px)">Phone tracking, social media, photo search, messaging app and business records tools for law enforcement, with provider legal-process guides and related legal developments.</p>
<p class="note" style="padding-right:clamp(0px,20vw,180px)">A listing is not an endorsement. Confirm legal authority, agency policy, platform terms, data handling and accuracy before use.</p></header>
<div class="row views" role="group" aria-label="View">{buttons}</div>
<section id="about" style="margin-top:24px" hidden><h2>About OSINT Casewatch</h2>
<p>OSINT Casewatch is a directory of phone tracking, phone lookup, social media collection and photo search tools that may support law enforcement investigations. It also follows legal developments that affect how those tools can be used.</p>
<h2 style="margin-top:18px">How it helps</h2>
<p>Finding the right tool can take hours of searching across vendor sites, code repositories and news. Casewatch puts them in one place so you can:</p>
<ul><li style="display:list-item;padding:0;border:0">Browse by need: phone, social media, photo search, messaging, business records or live collection</li>
<li style="display:list-item;padding:0;border:0">See which options are free, freemium or paid</li>
<li style="display:list-item;padding:0;border:0">Search by name, category or description</li>
<li style="display:list-item;padding:0;border:0">See where information comes from, with source labels and links</li>
<li style="display:list-item;padding:0;border:0">{"Get email updates about new tools" if CFG["signup"] == "open" else "Get email updates about new tools, by invitation"}</li></ul>
<p>Whether you are at a large agency or a small department with a limited budget, the goal is to make OSINT tools easier to discover and evaluate.</p>
<h2 style="margin-top:18px">How information is gathered</h2>
<p>OSINT Casewatch is a directory. It does not track phones, scrape social media or collect information about any person.</p>
<h3>Where listings come from</h3>
<ul class="plain"><li>A daily automated check of GitHub for new releases of selected tools and for new, related projects</li><li>Weekly AI-assisted web research for phone, social media and photo search tools</li><li>Vendor websites, code repositories, news and research reports</li></ul>
<p>New finds are reviewed by the site's maintainer before they are added. Descriptions may be drafted with AI assistance.</p>
<h3>Source labels</h3>
<ul class="plain"><li><strong>Official source:</strong> taken from the provider's or publisher's own page or repository</li><li><strong>Vendor claim:</strong> the company's own description of its product, not independently confirmed</li><li><strong>Third-party report:</strong> from news, research or another outside source</li><li><strong>Reviewed by maintainer:</strong> approved through the site's review queue</li></ul>
<p>"Last checked" is the date a source for the listing was last looked at. It does not mean the tool was tested. Prices and features can change, so confirm them with the provider.</p>
<h2 style="margin-top:18px">Please note</h2>
<p>Casewatch is independently run and is not an official government or law enforcement website. A listing is not an endorsement, and not every entry has been tested or verified. Some tools are limited to vetted or authorized users. Before using any tool, confirm your legal authority, agency policy, platform terms and the accuracy of results.</p></section>
<section id="subscribe" style="margin-top:24px" hidden><h2>Get new tools by email</h2>{signup}{privacy}</section>
<section id="compare" style="margin-top:24px" hidden><h2>Compare phone, social media, photo, messaging and business tools</h2>
<p class="muted">From vendor pages, code repositories and news reports. Confirm price and eligibility with the provider. On a small screen, swipe the table sideways.</p>{tables}</section>
<div id="list-area">
<div class="row" style="margin-top:8px"><input id="q" type="search" placeholder="Search name, category or description" aria-label="Search"></div>
<div class="row" role="group" aria-label="Price">{prices}</div>
<p id="script-note" class="muted" hidden>Scripts and software you install and run yourself. They need technical skill. Check the code, licence and agency IT policy before use.</p>
<p id="count" class="muted"></p><p class="muted">Legal considerations are general reminders, not legal advice.</p><ol>{''.join(rows)}</ol></div></main>
<script>
const btns=[...document.querySelectorAll("button[data-view]")],prices=[...document.querySelectorAll("button[data-price]")],q=document.getElementById("q"),li=[...document.querySelectorAll("ol li")];
let view="focus",price="";
function f(){{const s=view==="subscribe",a=view==="about",c=view==="compare";document.getElementById("compare").hidden=!c;document.getElementById("subscribe").hidden=!s;document.getElementById("about").hidden=!a;document.getElementById("list-area").hidden=s||a||c;let n=0;for(const x of li){{const d=x.dataset;const inView=view==="script"?d.script==="Yes":d.script!=="Yes"&&(!view||(view==="focus"?/phone|social/.test(d.focus):["phone","social","image","messaging","business"].includes(view)?d.focus.split(" ").includes(view):view==="live"?d.live==="Yes":d.section===view));const ok=inView&&(!price||d.price===price)&&x.textContent.toLowerCase().includes(q.value.toLowerCase());x.hidden=!ok;if(ok)n++}}
document.getElementById("script-note").hidden=view!=="script";for(const b of btns)b.setAttribute("aria-pressed",b.dataset.view===view);for(const b of prices)b.setAttribute("aria-pressed",b.dataset.price===price);document.getElementById("count").textContent=n+" of "+li.filter(x=>(x.dataset.script==="Yes")===(view==="script")).length+" entries, newest first"}}
for(const b of btns)b.onclick=()=>{{view=b.dataset.view;f()}};for(const b of prices)b.onclick=()=>{{price=b.dataset.price;f()}};q.oninput=f;f();
</script></body></html>"""
    os.makedirs("site", exist_ok=True)
    open("site/index.html", "w").write(page)
    print("built", len(rows), "entries")

if __name__ == "__main__":
    {"discover": discover, "publish": publish, "email": email, "close": close, "build": build}[sys.argv[1]]()
