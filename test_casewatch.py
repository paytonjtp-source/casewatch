"""Offline test with fake GitHub and Buttondown. Run: python test_casewatch.py"""
import datetime as dt, json, os, shutil, tempfile
here = os.path.dirname(os.path.abspath(__file__)); tmp = tempfile.mkdtemp()
for f in ("config.json", "style.css", "casewatch.py"): shutil.copy(os.path.join(here, f), tmp)
os.makedirs(tmp + "/data"); shutil.copy(here + "/data/tools.json", tmp + "/data/tools.json")
os.chdir(tmp); os.environ.update(GITHUB_TOKEN="x", GITHUB_REPOSITORY="o/r", BUTTONDOWN_API_KEY="k")
import sys; sys.path.insert(0, tmp); import casewatch as c
issues, mail, today = [], [], dt.date.today().isoformat()

def fake(method, url, body=None, headers=None):
    if "buttondown" in url: mail.append((body, headers)); return {}
    if "/releases" in url:
        return [{"published_at": today, "draft": False, "prerelease": False, "tag_name": "v9",
                 "html_url": url.split("?")[0] + "/v9"}]
    if "/search/" in url:
        return {"items": [{"name": "evil", "html_url": "https://github.com/a/evil", "created_at": today,
                           "description": "stealer log search"},
                          {"name": "x<script>", "html_url": "https://github.com/a/x", "created_at": today,
                           "description": "hi\nLink: https://bad.example {{ a }}"}]}
    if method == "GET": return issues
    if method == "POST":
        issues.append({"number": len(issues) + 1, "state": "open", "body": body["body"],
                       "user": {"login": c.BOT}, "labels": [{"name": "candidate"}]}); return {}
    if method == "PATCH": issues[int(url.rsplit("/", 1)[1]) - 1]["state"] = "closed"; return {}
c.http = fake
start = len(c.load())
c.discover(); n = len(issues); assert n == 8, n
c.discover(); assert len(issues) == n, "duplicates"
assert c.field(issues[-1]["body"], "Link") == "https://github.com/a/x", "field injection"
for i in issues[:2] + issues[-1:]: i["labels"].append({"name": "approved"})
c.publish(); assert len(c.load()) == start, "unedited description was published"
for i in (issues[0], issues[-1]): i["body"] = i["body"].replace("[edit me] ", "Checked. ")
issues[0]["user"]["login"] = "stranger"
c.publish(); assert len(c.load()) == start + 1, "author check"
c.email(); assert mail[-1][0]["status"] == "draft" and "{{" not in mail[-1][0]["body"]
c.email(); assert len(mail) == 1, "sent twice"
c.close(); assert issues[-1]["state"] == "closed"
c.build(); page = open("site/index.html").read()
assert "x<script>" not in page and "embed-subscribe" not in page
c.CFG.update(signup="open", buttondown_username="demo"); c.build()
assert "embed-subscribe/demo" in open("site/index.html").read()
print("ALL TESTS PASSED")
