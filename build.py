#!/usr/bin/env python3
"""Build Capitol Notes: fetch political RSS feeds, cluster duplicate stories,
rank by how many outlets ran them, and render index.html. Standard library only."""
import html, json, re, sys, urllib.request, concurrent.futures as cf
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

CFG = json.load(open("feeds.json"))
UA = {"User-Agent": "Mozilla/5.0 (compatible; CapitolNotes/1.0)"}
MAX_AGE = timedelta(hours=CFG.get("max_age_hours", 36))
STOP = set("a an the of in on at to for and or as is are was were be by with from after over amid says say said new its it his her their this that will not no up out into than".split())

def gnews(q):  # Google News RSS search feed
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:1d") + "&hl=en-US&gl=US&ceid=US:en"
import urllib.parse

def fetch(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            return ET.fromstring(r.read())
    except Exception as e:
        print("feed failed:", url, e, file=sys.stderr)
        return None

def parse(root, default_source):
    out = []
    if root is None: return out
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        src = (src_el.text if src_el is not None and src_el.text else default_source) or "Unknown"
        if src_el is not None and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        try:
            when = parsedate_to_datetime(it.findtext("pubDate"))
            if when.tzinfo is None: when = when.replace(tzinfo=timezone.utc)
        except Exception:
            when = datetime.now(timezone.utc)
        if title and link:
            out.append({"title": html.unescape(title), "link": link, "source": src.strip(), "when": when})
    return out

def tokens(t):
    return {w for w in re.findall(r"[a-z0-9']+", t.lower()) if w not in STOP and len(w) > 2}

def cluster(items):
    """Greedy clustering by title-token overlap."""
    groups = []
    for it in sorted(items, key=lambda x: x["when"], reverse=True):
        tk = tokens(it["title"]); it["tk"] = tk
        for g in groups:
            inter = len(tk & g["tk"]); union = len(tk | g["tk"]) or 1
            if inter / union >= 0.5 or (inter >= 4 and inter / min(len(tk), len(g["tk"])) >= 0.6):
                g["items"].append(it); g["tk"] |= tk; break
        else:
            groups.append({"items": [it], "tk": set(tk)})
    for g in groups:
        outlets = sorted({i["source"] for i in g["items"]})
        # prefer a direct (non-redirect) link, then the longest headline
        best = sorted(g["items"], key=lambda i: ("news.google.com" in i["link"], -len(i["title"])))[0]
        g.update(outlets=outlets, score=len(outlets), title=best["title"], link=best["link"], when=max(i["when"] for i in g["items"]))
    return groups

def load(feeds):
    jobs = []
    for f in feeds:
        url = gnews(f["q"]) if "q" in f else f["url"]
        jobs.append((url, f.get("name", ""), f.get("match")))
    with cf.ThreadPoolExecutor(8) as ex:
        roots = list(ex.map(lambda j: fetch(j[0]), jobs))
    items = []
    for (url, name, pat), root in zip(jobs, roots):
        got = parse(root, name)
        if pat: got = [i for i in got if re.search(pat, i["title"], re.I)]
        items += got
    now = datetime.now(timezone.utc)
    block = [b.lower() for b in CFG.get("block_sources", [])]
    items = [i for i in items if not any(b in i["source"].lower() or b in i["link"].lower() for b in block)]
    bt = CFG.get("block_titles")
    if bt: items = [i for i in items if not re.search(bt, i["title"], re.I)]
    return [i for i in items if now - i["when"] <= MAX_AGE], len(jobs), sum(r is not None for r in roots)

def esc(s): return html.escape(s, quote=True)

def link(g, cls="", upper=False):
    t = g["title"]
    if len(t) > 140: t = t[:137].rstrip() + "..."
    elif not upper: t += "..."
    c = f' class="{cls}"' if cls else ""
    return f'<a{c} href="{esc(g["link"])}" title="{esc(", ".join(g["outlets"]))}" rel="noopener">{esc(t)}</a>'

def build_page(page):
    sections, ok_total, n_total = {}, 0, 0
    slots = page["slots"]
    for key in sorted(set(slots.values())):
        feeds = page["sections"].get(key, [])
        items, n, ok = load(feeds); ok_total += ok; n_total += n
        sections[key] = cluster(items)
        sections[key].sort(key=lambda g: (g["score"], g["when"]), reverse=True)
    used, chosen = set(), []
    GENERIC = set("trump president administration house senate congress republican republicans democrats democratic white federal court national says american americans state states over amid report reports".split())
    def topic(t): return {w for w in tokens(t) if w not in GENERIC and len(w) > 3}
    def take(key, n, need=2):
        out = []
        for g in sections[key]:
            if g["link"] in used: continue
            tk = topic(g["title"])
            if any(len(tk & c) >= min(need, len(tk), len(c)) and tk & c for c in chosen): continue
            used.add(g["link"]); chosen.append(tk); out.append(g)
            if len(out) == n: break
        return out
    lead = take(slots["top"], 2, 1); tl = take(slots["top"], 4, 1)
    media = take(slots["media"], page.get("media_count", 10))
    cols = [take(slots[k], page.get("column_count", 15)) for k in ("col1", "col2", "col3")]
    def col(gs):
        h = []
        for i, g in enumerate(gs):
            cls = "hot" if i == 0 else ("it" if g["score"] <= 1 and i % 4 == 3 else "")
            h.append(link(g, cls))
            if i in (4, 9): h.append("<hr>")
        return "\n".join(h)
    ct = datetime.now(ZoneInfo(CFG.get("timezone", "America/Chicago")))
    nav = " | ".join(f'<a href="{p["file"]}"{" class=cur" if p is page else ""}>{esc(p["nav"])}</a>' for p in PAGES) + ' | <a href="elections.html">ELECTIONS</a>'
    out = open("template.html", encoding="utf-8").read()
    out = (out.replace("{{TITLE}}", esc(page["title"])).replace("{{LOGO}}", esc(page["logo"])).replace("{{NAV}}", nav)
              .replace("{{TL}}", "\n".join(link(g, upper=True) for g in tl))
              .replace("{{LEAD}}", "\n".join(link(g, "hot" if i == 0 else "", upper=True) for i, g in enumerate(lead)))
              .replace("{{MEDIA_TITLE}}", esc(page["media_title"]))
              .replace("{{MEDIA}}", "\n".join(link(g) for g in media))
              .replace("{{COL1}}", col(cols[0])).replace("{{COL2}}", col(cols[1])).replace("{{COL3}}", col(cols[2]))
              .replace("{{FOOT}}", f'{ct:%A, %B %-d, %Y} · updated {ct:%-I:%M %p} · {ok_total} of {n_total} feeds reporting. Headlines link to the original outlets.'))
    if ok_total == 0:
        print("all feeds failed for", page["file"], "- leaving it untouched", file=sys.stderr); return False
    open(page["file"], "w", encoding="utf-8").write(out)
    print("built", page["file"], ct.isoformat(), "feeds", ok_total, "/", n_total)
    return True

ELECTIONS = [
    ("2026-12-01", "Georgia General/Special Election Runoff", "Georgia", "https://sos.ga.gov/sites/default/files/forms/2026%20Election%20Calendar%20Summary.pdf"),
    ("2026-12-01", "General/Special Election Runoff (judges, school boards)", "Mississippi", "https://www.sos.ms.gov/content/documents/elections/2026%20Elections%20Calendar.pdf"),
    ("2026-12-12", "Local runoff elections from the Nov. 3 uniform date", "Texas", "https://www.sos.texas.gov/elections/laws/advisory2026-27-dec-12-runoff-election-law-calendar.shtml"),
    ("2027-02-06", "Special primary: state House districts 77 and 103", "Louisiana", "https://www.sos.la.gov/elections-voting/ways-to-vote"),
    ("2027-05-18", "Primary election", "Kentucky", "https://elect.ky.gov/Voters/Pages/Voting-In-Person-and-By-Mail.aspx"),
    ("2027-08-03", "Primary election", "Mississippi", "https://www.sos.ms.gov/sites/default/files/publications/State%20&%20County%20Officials_2026.pdf"),
    ("2027-08-31", "Primary runoff election", "Mississippi", "https://www.sos.ms.gov/sites/default/files/publications/State%20&%20County%20Officials_2026.pdf"),
    ("2027-10-09", "Gubernatorial primary (dates subject to change by legislature)", "Louisiana", "https://www.sos.la.gov/media/byfpyc5f/elections-calendar-2027.pdf"),
    ("2027-11-02", "General election", "Kentucky", "https://vrsws.sos.ky.gov/ovrweb/govoteky/"),
    ("2027-11-02", "General election (statewide offices)", "Mississippi", "https://www.sos.ms.gov/sites/default/files/publications/State%20&%20County%20Officials_2026.pdf"),
    ("2027-11-20", "General election (dates subject to change by legislature)", "Louisiana", "https://www.sos.la.gov/media/byfpyc5f/elections-calendar-2027.pdf"),
    ("2027-11-30", "General runoff election", "Mississippi", "https://www.sos.ms.gov/sites/default/files/publications/State%20&%20County%20Officials_2026.pdf"),
    ("2028-11-07", "U.S. presidential election", "Nationwide", "https://www.usa.gov/presidential-election-process"),
]

def build_elections():
    ct = datetime.now(ZoneInfo(CFG.get("timezone", "America/Chicago")))
    today = ct.date()
    rows = []
    for d, what, where, url in sorted(ELECTIONS):
        dt = datetime.strptime(d, "%Y-%m-%d").date()
        if dt < today: continue
        n = (dt - today).days
        when = "TODAY" if n == 0 else ("TOMORROW" if n == 1 else f"in {n} days")
        rows.append(f'<a class="er" href="{esc(url)}" rel="noopener"><span class="ed">{dt:%b %-d, %Y}</span> <b>{esc(where)}</b>: {esc(what)} <i>({when})</i></a>')
    nav = " | ".join(f'<a href="{p["file"]}">{esc(p["nav"])}</a>' for p in PAGES) + ' | <a href="elections.html" class=cur>ELECTIONS</a>'
    tpl = open("template.html", encoding="utf-8").read()
    head = tpl[:tpl.index('<div class="tl">')].replace("{{TITLE}}", "Capitol Notes - Upcoming Elections")
    head = head.replace("</style>", ".er{margin:0 0 10px}.ed{display:inline-block;min-width:110px;color:#c00}</style>")
    body = (f'<div class="logo">CAPITOL NOTES</div><div class="nav">{nav}</div>'
            f'<div class="media" style="column-count:1"><span class="mh">UPCOMING ELECTIONS</span>' + "\n".join(rows) + '</div>'
            f'<div class="foot">Dates come from state election offices, usa.gov and the FEC; each line links to its source. Dates can change, so check your state election office. Updated {ct:%B %-d, %Y}. Past dates drop off automatically.</div></body></html>')
    open("elections.html", "w", encoding="utf-8").write(head + body)
    print("built elections.html", len(rows), "upcoming")

MAIN = {"file": "index.html", "nav": "NEWS", "title": "Capitol Notes", "logo": "CAPITOL NOTES",
        "media_title": CFG.get("elections_title", "CAMPAIGNS & CONGRESS"), "media_count": CFG.get("elections_count", 10),
        "column_count": CFG.get("column_count", 15), "sections": CFG["sections"],
        "slots": {"top": "top", "media": "elections", "col1": "washington", "col2": "world", "col3": "justice"}}
PAGES = [MAIN] + CFG.get("pages", [])

def main():
    results = [build_page(p) for p in PAGES]
    build_elections()
    if not any(results): sys.exit("every page failed; nothing was updated")

if __name__ == "__main__":
    main()
