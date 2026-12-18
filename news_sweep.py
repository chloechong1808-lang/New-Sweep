#!/usr/bin/env python3
"""
News Sweep - daily digest for a leveraged-finance banker.
Countries: Vietnam, Indonesia, Singapore, India, Japan, Korea, US.
Sources:   CNA, BBC, Al Jazeera, NYT, SCMP, Times of India, Bloomberg.
Zero LLM, zero paid APIs, Python standard library only.

Usage:
  python news_sweep.py --check-feeds     # which feeds work from this machine?
  python news_sweep.py                   # build output/digest-YYYY-MM-DD.html
  python news_sweep.py --send            # build and email it
  python news_sweep.py --demo            # offline preview on sample data
"""
import argparse, concurrent.futures as cf, datetime as dt, email.utils, html, json
import math, os, re, smtplib, ssl, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# ----------------------------------------------------------------- CONFIG ---
TIMEZONE = os.getenv("DIGEST_TZ", "Asia/Singapore")   # for the date shown in the email
WINDOW_HOURS = int(os.getenv("WINDOW_HOURS", "36"))    # ignore stories older than this
COUNTRY_ORDER = ["Vietnam", "Indonesia", "Singapore", "India", "Japan", "Korea", "US"]

# name -> list of (feed_url, is_business_feed)
FEEDS = {
    "CNA": [
        ("https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6511", False),  # Asia
        ("https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6936", True),   # Business
        ("https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=10416", False), # Singapore
        ("https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6311", False),  # World
    ],
    "BBC": [
        ("https://feeds.bbci.co.uk/news/world/asia/rss.xml", False),
        ("https://feeds.bbci.co.uk/news/world/asia/india/rss.xml", False),
        ("https://feeds.bbci.co.uk/news/business/rss.xml", True),
        ("https://feeds.bbci.co.uk/news/technology/rss.xml", False),
        ("https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml", False),
    ],
    "Al Jazeera": [
        ("https://www.aljazeera.com/xml/rss/all.xml", False),
    ],
    "NYT": [
        ("https://rss.nytimes.com/services/xml/rss/nyt/AsiaPacific.xml", False),
        ("https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", True),
        ("https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml", False),
        ("https://rss.nytimes.com/services/xml/rss/nyt/US.xml", False),
        ("https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml", True),
    ],
    "SCMP": [
        ("https://www.scmp.com/rss/91/feed", False),   # Asia
        ("https://www.scmp.com/rss/92/feed", True),    # Economy / business
        ("https://www.scmp.com/rss/96/feed", False),   # Tech
    ],
    "Times of India": [
        ("https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms", False),  # India
        ("https://timesofindia.indiatimes.com/rssfeeds/1898055.cms", True),       # Business
        ("https://timesofindia.indiatimes.com/rssfeeds/296589292.cms", False),    # World
    ],
    "Bloomberg": [
        ("https://feeds.bloomberg.com/markets/news.rss", True),
        ("https://feeds.bloomberg.com/technology/news.rss", True),
        ("https://feeds.bloomberg.com/business/news.rss", True),
    ],
}

# Google News RSS is used as a targeted supplement, restricted to your 7 sources.
SITE_DOMAINS = {
    "channelnewsasia.com": "CNA", "bbc.com": "BBC", "bbc.co.uk": "BBC",
    "aljazeera.com": "Al Jazeera", "nytimes.com": "NYT", "scmp.com": "SCMP",
    "indiatimes.com": "Times of India", "bloomberg.com": "Bloomberg",
}
SITE_FILTER = " OR ".join(f"site:{d}" for d in
    ["channelnewsasia.com", "bbc.com", "bbc.co.uk", "aljazeera.com",
     "nytimes.com", "scmp.com", "timesofindia.indiatimes.com", "bloomberg.com"])
GNEWS_TERMS = {
    "Vietnam": "Vietnam", "Indonesia": "Indonesia", "Singapore": "Singapore",
    "India": "India", "Japan": "Japan", "Korea": '"South Korea"', "US": '"United States"',
}
GNEWS_TOPICS = [
    '"data center" OR "data centre" OR hyperscale',
    "loan OR bank OR financing OR \"private credit\" OR \"leveraged\" OR bonds",
    "AI OR economy OR markets",
]

# --------------------------------------------------------------- KEYWORDS ---
I = re.I
COUNTRY_RX = {
    "Vietnam": re.compile(r"\b(Vietnam\w*|Hanoi|Ho Chi Minh|Saigon|VinFast|Vingroup|Viettel|Vietcombank|Haiphong)\b", I),
    "Indonesia": re.compile(r"\b(Indonesia\w*|Jakarta|Prabowo|Bank Indonesia|Danantara|Batam|Rupiah|Bank Mandiri|Johor-Batam|Nusantara|GoTo Group|Sinar Mas)\b", I),
    "Singapore": re.compile(r"\b(Singapore\w*|Temasek|DBS|OCBC|UOB|SGX|Sembcorp|Keppel|Straits Times|Changi)\b|(?-i:\b(MAS|GIC)\b)", I),
    "India": re.compile(r"\b(India\w*|New Delhi|Mumbai|Modi|Sensex|Nifty|Adani|Reliance|Tata|SEBI|Rupee|Bengaluru|Bangalore|Hyderabad|Chennai|Infosys|HDFC|ICICI|Lok Sabha)\b|(?-i:\b(RBI|SBI)\b)", I),
    "Japan": re.compile(r"\b(Japan\w*|Tokyo|Bank of Japan|Nikkei|Yen|SoftBank|MUFG|Mizuho|SMBC|Sumitomo Mitsui|Toyota|Takaichi|Osaka)\b|(?-i:\bBOJ\b)", I),
    "Korea": re.compile(r"\b(South Korea\w*|Seoul|Samsung|SK Hynix|Bank of Korea|KOSPI|Hyundai|Kakao|Naver|Korean won|Lee Jae-myung)\b", I),
    "US": None,
}
# US: acronyms (US, Fed, SEC) are case-sensitive; names are case-insensitive
COUNTRY_RX["US"] = re.compile(
    r"(?:\b(?:U\.S\.|US|USA|Fed|SEC|FDIC|Dow)\b)|(?i:\b(?:United States|Americans?|Washington|Wall Street|Federal Reserve|Treasury|Trump|White House|Congress|Senate|Nasdaq|S&P 500|Pentagon|Commerce Department)\b)")
NORTH_KOREA = re.compile(r"North Korea", I)

DC_RX = re.compile(r"data ?cent(?:er|re)s?|hyperscal\w*|colocation|\bGPU (?:cluster|farm)s?\b|AI (?:campus|factory|factories|infrastructure|hub)|server farms?|cloud region|gigawatts?|\bGW\b|Stargate|AI compute|compute capacity|subsea cable|submarine cable", I)
AI_RX = re.compile(r"(?-i:\bAI\b)|artificial intelligence|OpenAI|Nvidia|Anthropic|generative|chatbot|semiconductor|chipmaker|\bchips?\b|DeepSeek|\bLLMs?\b|TSMC|SK Hynix|Samsung Electronics", I)
FIN_RX = re.compile(r"\bloans?\b|syndicat\w+|leveraged|\bLBO\b|buyout|private credit|\bbanks?\b|banking|lenders?|lending|financing|refinanc\w+|\bbonds?\b|\bdebt\b|\bcredit\b|\bCLOs?\b|high-yield|junk|covenant|\bIPO\b|M&A|acquisition|takeover|interest rates?|rate (?:cut|hike)s?|central bank|\bspreads?\b|defaults?|restructur\w+|private equity|\bfunds?\b|investors?|valuation|bubble", I)
NOISE_RX = re.compile(r"\b(football|soccer|cricket|IPL|premier league|tennis|golf|olympic\w*|celebrity|actor|actress|bollywood|k-pop|film review|box office|recipe|horoscope|fashion|concert|oscars?|grammy|royal family|obituary|dies at|murder|stabbing|weather|typhoon|earthquake|zodiac|lottery|wedding)\b", I)

# ---- perspective lexicons (stem prefixes) ----
NEG = ("concern", "fear", "risk", "warn", "slump", "plung", "crisis", "crackdown", "bubble", "probe",
       "ban", "curb", "delay", "fall", "drop", "loss", "tension", "strain", "threat", "default", "scrutin",
       "backlash", "struggl", "slash", "sanction", "shortage", "downgrad", "pressure", "worr", "slow", "cut", "halt", "block")
POS = ("surge", "boom", "record", "growth", "boost", "rall", "jump", "soar", "win", "deal", "invest",
       "expand", "rise", "gain", "strong", "approv", "launch", "secur", "rebound", "eas", "beat", "upgrad",
       "optimis", "back", "partner", "open")
LENS = {
    "Markets & finance": ("market", "share", "stock", "bond", "loan", "bank", "invest", "fund", "profit", "valuation", "financ", "credit", "yield", "currenc", "rate", "ipo", "earning"),
    "Policy & politics": ("govern", "minister", "law", "regulat", "polic", "parliament", "tariff", "sanction", "election", "president", "senate", "court", "ban", "bill", "tax", "trade"),
    "Tech & industry": ("chip", "ai", "data", "cloud", "power", "grid", "energy", "factory", "plant", "capacity", "supply", "semiconductor", "server", "model", "software"),
    "Society & people": ("worker", "job", "resident", "protest", "communit", "household", "consumer", "student", "families", "health", "wage", "union"),
    "Geopolitics & security": ("china", "beijing", "war", "military", "defen", "security", "alliance", "tension", "export control", "taiwan", "russia", "missile"),
}
STOP = set("""a an the and or of to in on for with at by from as is are was were be been it its this that these those after over into amid
says said say will would could may might new more most than about up out off not no but has have had his her their they he she we you i us
news report reports year years week day today also who what when where how why can just now still into one two three first last
""".split())

# ---------------------------------------------------------------- HELPERS ---
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept": "application/rss+xml, application/xml, text/xml, */*"}


def fetch(url, tries=2, timeout=20):
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            err = e
            time.sleep(1.5 * (i + 1))
    raise err


def clean_text(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"(The post .*? appeared first on .*|Read more.*|Continue reading.*|\[\u2026\].*)$", "", s, flags=re.I).strip()
    return s


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except Exception:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def parse_feed(raw, source, is_biz):
    raw = re.sub(rb"&(?!#?\w+;)", b"&amp;", raw)          # repair bare ampersands
    root = ET.fromstring(raw)
    items = []
    def txt(el, *names):
        for n in names:
            for child in el.iter():
                tag = child.tag.split("}")[-1]
                if tag == n and child.text and child.text.strip():
                    return child.text
        return ""
    entries = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    for e in entries:
        title = clean_text(txt(e, "title"))
        if not title:
            continue
        link = txt(e, "link")
        if not link:
            for c in e:
                if c.tag.split("}")[-1] == "link" and c.attrib.get("href"):
                    link = c.attrib["href"]; break
        summ = clean_text(txt(e, "description", "summary", "encoded", "content"))
        when = parse_date(txt(e, "pubDate", "published", "updated", "date"))
        items.append({"title": title, "summary": summ, "link": link.strip(), "when": when,
                      "source": source, "biz": is_biz})
    return items


def parse_gnews(raw, hint=""):
    raw = re.sub(rb"&(?!#?\w+;)", b"&amp;", raw)
    root = ET.fromstring(raw)
    out = []
    for e in root.iter("item"):
        title = clean_text(e.findtext("title") or "")
        src_el = e.find("source")
        dom = (src_el.attrib.get("url", "") if src_el is not None else "")
        name = None
        for d, n in SITE_DOMAINS.items():
            if d in dom:
                name = n; break
        if not name or not title:
            continue
        suffix = f" - {src_el.text}" if src_el is not None and src_el.text else ""
        if suffix and title.endswith(suffix):
            title = title[: -len(suffix)]
        out.append({"title": title, "summary": "", "link": (e.findtext("link") or "").strip(),
                    "when": parse_date(e.findtext("pubDate")), "source": name, "biz": True})
    return out


def gnews_url(country, topic):
    q = f"{GNEWS_TERMS[country]} ({topic}) ({SITE_FILTER}) when:2d"
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=en-US&gl=US&ceid=US:en"


def collect(use_gnews=True):
    jobs = []
    for src, feeds in FEEDS.items():
        for url, biz in feeds:
            jobs.append(("feed", src, url, biz))
    if use_gnews:
        for c in COUNTRY_ORDER:
            for t in GNEWS_TOPICS:
                jobs.append(("gnews", "GoogleNews", gnews_url(c, t), True))
    results, health = [], []

    def run(job):
        kind, src, url, biz = job
        try:
            raw = fetch(url)
            its = parse_feed(raw, src, biz) if kind == "feed" else parse_gnews(raw)
            return job, its, None
        except Exception as e:  # noqa
            return job, [], f"{type(e).__name__}: {e}"

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for job, its, err in ex.map(run, jobs):
            results.extend(its)
            health.append((job[1], job[2], len(its), err))
    return results, health


# -------------------------------------------------------------- ANALYSIS ---
def tokens(s):
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9\-']+", s.lower()):
        w = re.sub(r"'s$", "", w)
        if w in STOP or len(w) < 3:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def tag_countries(it):
    t, s = it["title"], it["summary"][:400]
    tags = {}
    for c, rx in COUNTRY_RX.items():
        score = 3 * len(rx.findall(t)) + len(rx.findall(s))
        if c == "Korea" and NORTH_KOREA.search(t + s) and not re.search(r"South Korea|Seoul", t + s):
            score = 0
        if score >= 3 or (score >= 2 and not tags):
            tags[c] = score
    # US acronym heuristics: "US" in a headline about another country usually means a trade/tariff angle
    return tags


def enrich(items, cutoff):
    seen, out = set(), []
    for it in items:
        if it["when"] and it["when"] < cutoff:
            continue
        key = re.sub(r"\W+", "", it["title"].lower())[:80]
        if key in seen:
            continue
        seen.add(key)
        text = it["title"] + " " + it["summary"][:300]
        it["countries"] = tag_countries(it)
        it["dc"] = bool(DC_RX.search(it["title"])) or len(DC_RX.findall(it["summary"])) >= 2
        it["ai"] = bool(AI_RX.search(text))
        it["fin"] = bool(FIN_RX.search(text))
        it["noise"] = bool(NOISE_RX.search(it["title"]))
        if it["countries"] or (it["dc"] and it["fin"]) or (it["ai"] and it["fin"]):
            out.append(it)
    return out


def vectorize(items):
    df = Counter()
    docs = []
    for it in items:
        toks = tokens(it["title"]) * 2 + tokens(it["summary"][:250])
        c = Counter(toks)
        docs.append(c); df.update(c.keys())
    n = len(items)
    idf = {w: math.log((n + 1) / (d + 0.5)) for w, d in df.items()}
    vecs = []
    for c in docs:
        v = {w: (1 + math.log(f)) * idf[w] for w, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / norm for w, x in v.items()})
    return vecs, idf


def cos(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


ENT_STOP = {"wall", "street", "bank", "banks", "south", "north", "asia", "global", "world", "china", "chinese"}


def entities(title):
    return {w.lower() for w in re.findall(r"\b[A-Z][a-zA-Z]{3,}\b", title)} - STOP - ENT_STOP


def cluster(items, threshold=float(os.getenv("CLUSTER_THRESHOLD", "0.30"))):
    items.sort(key=lambda i: i["when"] or dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc), reverse=True)
    vecs, idf = vectorize(items)
    ents = [entities(i["title"]) for i in items]
    clusters, cset = [], []   # member indices; union of country tags per cluster
    for idx in range(len(items)):
        mine = set(items[idx]["countries"])
        best, best_sim = None, 0.0
        for ci, members in enumerate(clusters):
            if mine and cset[ci] and not (mine & cset[ci]):
                continue                                   # different countries: never the same story
            sims = [cos(vecs[idx], vecs[m]) for m in members]
            s_max, s_mean = max(sims), sum(sims) / len(sims)
            shared = max(len(ents[idx] & ents[m]) for m in members)
            eff = s_max + (0.08 * min(shared, 2) if s_max > 0.12 else 0)
            need = threshold if (mine and cset[ci]) else threshold + 0.12   # untagged items need a closer match
            if eff >= need and s_mean >= 0.12 and eff > best_sim:
                best, best_sim = ci, eff
        if best is not None:
            clusters[best].append(idx); cset[best] |= mine
        else:
            clusters.append([idx]); cset.append(set(mine))
    return [make_cluster(i, [items[m] for m in mem], idf) for i, mem in enumerate(clusters)]


def make_cluster(cid, members, idf):
    now = dt.datetime.now(dt.timezone.utc)
    sources = sorted({m["source"] for m in members})
    cscores = Counter()
    for m in members:
        for c, s in m["countries"].items():
            cscores[c] += s
    frac = lambda k: sum(1 for m in members if m[k]) / len(members)
    newest = max((m["when"] for m in members if m["when"]), default=now)
    age_h = max(0.0, (now - newest).total_seconds() / 3600)
    score = (3.0 * (len(sources) - 1) + 0.5 * min(len(members), 6) + 2.0 * math.exp(-age_h / 24)
             + 2.5 * (frac("fin") > 0.4) + 1.5 * (frac("ai") > 0.4) + 1.0 * (frac("biz") > 0.5)
             - 6.0 * (frac("noise") > 0.4))
    dc = any(m["dc"] for m in members)
    return {"id": cid, "items": members, "sources": sources, "cscores": cscores,
            "primary": cscores.most_common(1)[0][0] if cscores else None,
            "score": score, "dc": dc, "fin": frac("fin") > 0.4, "ai": frac("ai") > 0.4,
            "age_h": age_h, "idf": idf}


# ------------------------------------------------------------- SELECTION ---
def select(clusters):
    used, picks = set(), {}
    def key(c, country, dc_bonus=0.0):
        return c["score"] + (5.0 if c["primary"] == country else 0.0) + dc_bonus
    for country in COUNTRY_ORDER:
        pool = [c for c in clusters if c["id"] not in used and country in c["cscores"]]
        chosen = []
        dcs = sorted([c for c in pool if c["dc"]], key=lambda c: -key(c, country, 3.0 * c["fin"]))
        if dcs:
            chosen.append(("DC", dcs[0])); used.add(dcs[0]["id"])
        rest = sorted([c for c in pool if not c["dc"] and c["id"] not in used and c["score"] > -1],
                      key=lambda c: -key(c, country))
        for c in rest:
            if len(chosen) >= 3:
                break
            chosen.append(("NEWS", c)); used.add(c["id"])
        picks[country] = chosen
    # cross-border "banks x AI / data centres" watch, from stories not already used
    glob = [c for c in clusters if c["id"] not in used and c["fin"] and (c["dc"] or c["ai"]) and c["score"] > 0]
    glob.sort(key=lambda c: -(c["score"] + 3 * c["dc"]))
    picks["_GLOBAL"] = [("WATCH", c) for c in glob[:4]]
    return picks


# --------------------------------------------------------- SUMMARISATION ---
SRC_PRIORITY = ["Bloomberg", "NYT", "BBC", "CNA", "SCMP", "Al Jazeera", "Times of India"]


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\u201c\"'])", text)
    return [p.strip() for p in parts if 35 <= len(p.strip()) <= 320]


def headline(c):
    core = Counter()
    for m in c["items"]:
        core.update(set(tokens(m["title"])))
    def k(m):
        ov = sum(core[w] for w in set(tokens(m["title"])))
        L = len(m["title"])
        pri = SRC_PRIORITY.index(m["source"]) if m["source"] in SRC_PRIORITY else 9
        return (-ov / max(len(tokens(m["title"])), 1), 0 if 40 <= L <= 140 else 1, pri)
    best = sorted(c["items"], key=k)[0]
    t = best["title"].strip().rstrip(" :;,-")
    if t and t[-1] not in ".!?\"'\u201d":
        t += "."
    return t


def detail(c, max_words=int(os.getenv("DETAIL_WORDS", "130")), max_sent=5):
    core = Counter()
    for m in c["items"]:
        core.update(set(tokens(m["title"] + " " + m["summary"][:300])))
    head_tokens = set(tokens(headline(c)))
    cand, order = [], 0
    pool = [(m["source"], m["summary"]) for m in sorted(c["items"], key=lambda m: SRC_PRIORITY.index(m["source"]) if m["source"] in SRC_PRIORITY else 9)]
    pool += c.get("body", [])
    for src, text in pool:
        for pos, s in enumerate(sentences(text)):
            toks = set(tokens(s))
            if not toks:
                continue
            if len(toks & head_tokens) / len(toks) > 0.85:      # just repeats the headline
                continue
            sc = sum(core[w] * c["idf"].get(w, 1.0) for w in toks) / math.sqrt(len(toks))
            cand.append((sc, order, pos, s, toks)); order += 1
    cand.sort(key=lambda x: -x[0])
    chosen, words = [], 0
    for sc, o, pos, s, toks in cand:
        if any(len(toks & t2) / max(min(len(toks), len(t2)), 1) > 0.5 for *_, t2 in chosen):
            continue
        w = len(s.split())
        if words + w > max_words and chosen:
            continue
        chosen.append((sc, o, pos, s, toks)); words += w
        if len(chosen) >= max_sent:
            break
    chosen.sort(key=lambda x: (x[2], x[1]))                     # earliest sentences first = reads naturally
    return " ".join(x[3] for x in chosen)


def tone(text):
    toks = tokens(text)
    neg = sum(1 for w in toks if w.startswith(NEG))
    pos = sum(1 for w in toks if w.startswith(POS))
    if neg - pos >= 1 and neg >= 1: return "cautious"
    if pos - neg >= 1 and pos >= 1: return "positive"
    return "neutral"


def lens(text):
    toks = tokens(text)
    sc = {k: sum(1 for w in toks if w.startswith(v)) for k, v in LENS.items()}
    k, v = max(sc.items(), key=lambda kv: kv[1])
    return k if v >= 2 else "General"


def perspectives(c):
    by_src = {}
    for m in c["items"]:
        by_src.setdefault(m["source"], []).append(m)
    if len(by_src) < 2:
        return None
    all_df = Counter()
    for ms in by_src.values():
        all_df.update(set(tokens(" ".join(m["title"] + " " + m["summary"][:250] for m in ms))))
    rows = []
    for src in sorted(by_src, key=lambda s: SRC_PRIORITY.index(s) if s in SRC_PRIORITY else 9):
        ms = by_src[src]
        m = sorted(ms, key=lambda m: -len(m["summary"]))[0]
        text = " ".join(x["title"] + " " + x["summary"][:250] for x in ms)
        mine = set(tokens(text))
        uniq = sorted((w for w in mine if all_df[w] == 1 and c["idf"].get(w, 0) > 2.0),
                      key=lambda w: -c["idf"][w])[:3]
        snippet = (sentences(m["summary"]) or [""])[0]
        if len(snippet.split()) > 28:
            snippet = " ".join(snippet.split()[:28]) + "\u2026"
        rows.append({"source": src, "title": m["title"], "snippet": snippet, "link": m["link"],
                     "tone": tone(text), "lens": lens(text), "emphasis": uniq})
    tones = {r["tone"] for r in rows}
    lenses = {r["lens"] for r in rows if r["lens"] != "General"}
    differ = ("cautious" in tones and "positive" in tones) or len(lenses) > 1
    return {"rows": rows, "differ": differ}



# ---------------------------------------------------- ARTICLE ELABORATION ---
OPEN_SOURCES = ["BBC", "CNA", "Al Jazeera", "Times of India", "SCMP"]   # Bloomberg/NYT are paywalled
BOILER = re.compile(r"cookie|subscribe|sign up|newsletter|copyright|all rights reserved|follow us|advertisement|read more|click here|privacy policy|terms of use|whatsapp|download our app", I)


def extract_paragraphs(page, limit=10):
    page = re.sub(r"(?is)<(script|style|nav|footer|aside|figure|form)[^>]*>.*?</\1>", " ", page)
    out = []
    for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", page):
        t = clean_text(p)
        if len(t) >= 60 and not BOILER.search(t):
            out.append(t)
        if len(out) >= limit:
            break
    return out


def elaborate(picks):
    """Fetch the opening paragraphs of one open-access article per selected story."""
    clusters = [c for sel in picks.values() for _, c in sel]
    def job(c):
        for src in OPEN_SOURCES:
            for m in c["items"]:
                if m["source"] == src and m["link"] and "news.google.com" not in m["link"]:
                    try:
                        paras = extract_paragraphs(fetch(m["link"], tries=1, timeout=15).decode("utf-8", "ignore"))
                        if paras:
                            return c, [(src, " ".join(paras[:6]))]
                    except Exception:
                        pass
        return c, []
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for c, body in ex.map(job, clusters):
            c["body"] = body


# ------------------------------------------------------------- RENDERING ---
E = html.escape
CHIP = {"DC": ("#0b5cad", "DATA CENTRE"), "AI": ("#6b3fa0", "AI"), "FIN": ("#1a7f4b", "BANKS / CREDIT"),
        "WATCH": ("#b45309", "CROSS-BORDER")}
TONE_COL = {"cautious": "#b3261e", "positive": "#1a7f4b", "neutral": "#5f6368"}


def chip(label, color):
    return (f'<span style="display:inline-block;background:{color};color:#fff;font-size:10px;font-weight:700;'
            f'letter-spacing:.5px;padding:2px 7px;border-radius:3px;margin-right:5px">{E(label)}</span>')


def render_story(n, kind, c):
    h = headline(c)
    d = detail(c)
    chips = ""
    if c["dc"]: chips += chip(*CHIP["DC"])
    if c["ai"]: chips += chip(*CHIP["AI"])
    if c["fin"]: chips += chip(*CHIP["FIN"])
    if kind == "WATCH": chips = chip(*CHIP["WATCH"]) + chips
    links = " &middot; ".join(
        f'<a href="{E(m["link"])}" style="color:#0b5cad;text-decoration:none">{E(m["source"])}</a>'
        for m in sorted({m["source"]: m for m in c["items"] if m["link"]}.values(),
                        key=lambda m: SRC_PRIORITY.index(m["source"]) if m["source"] in SRC_PRIORITY else 9))
    out = [f'<div style="margin:0 0 18px 0;padding:0 0 14px 0;border-bottom:1px solid #e6e6e6">']
    out.append(f'<div style="margin-bottom:4px">{chips}</div>')
    out.append(f'<div style="font-size:16px;font-weight:700;line-height:1.35;color:#111">{n}. {E(h)}</div>')
    if d:
        out.append(f'<div style="font-size:14px;line-height:1.5;color:#333;margin-top:5px">{E(d)}</div>')
    else:
        out.append('<div style="font-size:13px;color:#777;margin-top:5px;font-style:italic">Paywalled or headline-only feed: open the link for detail.</div>')
    p = perspectives(c)
    if p:
        if p["differ"]:
            out.append('<div style="margin-top:8px;font-size:12px;font-weight:700;color:#b45309">&#9888; Sources frame this differently</div>')
            out.append('<table style="border-collapse:collapse;margin-top:4px;font-size:12.5px;width:100%">')
            for r in p["rows"]:
                emph = f' &middot; <i>stresses: {E(", ".join(r["emphasis"]))}</i>' if r["emphasis"] else ""
                snip = f'<br><span style="color:#555">{E(r["snippet"])}</span>' if r["snippet"] else ""
                out.append(
                    f'<tr><td style="vertical-align:top;padding:4px 8px 4px 0;white-space:nowrap;font-weight:700;color:#222">{E(r["source"])}</td>'
                    f'<td style="padding:4px 0;color:#222"><a href="{E(r["link"])}" style="color:#222;text-decoration:none">{E(r["title"])}</a>{snip}'
                    f'<br><span style="color:{TONE_COL[r["tone"]]};font-size:11.5px">{r["tone"]}</span>'
                    f'<span style="color:#888;font-size:11.5px"> &middot; lens: {E(r["lens"])}{emph}</span></td></tr>')
            out.append("</table>")
        else:
            out.append('<div style="margin-top:8px;font-size:12px;font-weight:700;color:#5f6368">Sources broadly aligned</div>')
            for r in p["rows"]:
                out.append(f'<div style="font-size:12px;color:#555;margin-top:2px"><b>{E(r["source"])}</b>: '
                           f'<a href="{E(r["link"])}" style="color:#555;text-decoration:none">{E(r["title"])}</a></div>')
    else:
        out.append(f'<div style="margin-top:6px;font-size:12px;color:#5f6368">Single-source so far ({E(c["sources"][0])}).</div>')
    out.append(f'<div style="margin-top:6px;font-size:12px;color:#777">Read: {links}</div></div>')
    return "".join(out)


def render(picks, health, demo=False):
    tz = get_tz()
    today = dt.datetime.now(tz).strftime("%A, %d %B %Y")
    ok = sum(1 for h in health if not h[3]); tot = len(health)
    parts = [f'<div style="font-family:Segoe UI,Helvetica,Arial,sans-serif;max-width:760px;margin:auto;padding:18px;color:#111">',
             f'<div style="font-size:22px;font-weight:800">Market &amp; AI News Sweep</div>',
             f'<div style="font-size:13px;color:#666;margin:2px 0 14px">{E(today)} &middot; last {WINDOW_HOURS}h &middot; feeds OK {ok}/{tot}</div>']
    if demo:
        parts.append('<div style="background:#fff4e5;border:1px solid #f0b865;padding:8px 10px;font-size:12.5px;margin-bottom:14px">'
                     '<b>DEMO PREVIEW.</b> Headlines below are invented sample text to show the layout. They are not real news.</div>')
    g = picks.get("_GLOBAL", [])
    if g:
        parts.append('<div style="font-size:17px;font-weight:800;background:#fdf3e3;padding:6px 10px;margin:8px 0 12px">'
                     'Banks &times; AI / data centres: cross-border watch</div>')
        for n, (k, c) in enumerate(g, 1):
            parts.append(render_story(n, k, c))
    for country in COUNTRY_ORDER:
        sel = picks.get(country, [])
        parts.append(f'<div style="font-size:17px;font-weight:800;background:#eef3fa;padding:6px 10px;margin:22px 0 12px">{E(country)}</div>')
        if not sel:
            parts.append('<div style="color:#777;font-size:13px">No qualifying stories in the window.</div>')
            continue
        if not any(k == "DC" for k, _ in sel):
            parts.append('<div style="color:#777;font-size:12.5px;margin-bottom:8px">No data-centre story today; third slot filled with another top story.</div>')
        for n, (k, c) in enumerate(sel, 1):
            parts.append(render_story(n, k, c))
    bad = [h for h in health if h[3]]
    if bad:
        parts.append('<div style="font-size:11.5px;color:#999;margin-top:20px">Feeds that failed: ' +
                     E("; ".join(sorted({h[0] for h in bad}))) + ". Run <code>--check-feeds</code> for details.</div>")
    parts.append('<div style="font-size:11.5px;color:#999;margin-top:10px;border-top:1px solid #eee;padding-top:8px">'
                 'Built with rule-based text extraction, no AI model. "Tone" and "lens" are keyword heuristics: use them to spot '
                 'where framings might differ, then read the sources. Summaries use publisher RSS snippets; some outlets share headlines only.</div></div>')
    return "".join(parts)


def render_text(picks):
    lines = []
    for country in ["_GLOBAL"] + COUNTRY_ORDER:
        sel = picks.get(country, [])
        if not sel: continue
        lines.append(("\nCROSS-BORDER WATCH" if country == "_GLOBAL" else "\n" + country.upper()))
        for n, (k, c) in enumerate(sel, 1):
            lines.append(f"{n}. {headline(c)}")
            d = detail(c)
            if d: lines.append("   " + d)
            lines.append("   " + " | ".join(f"{m['source']}: {m['link']}" for m in c["items"][:3] if m["link"]))
    return "\n".join(lines)


def get_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(TIMEZONE)
    except Exception:
        return dt.timezone.utc


# ------------------------------------------------------------------ MAIL ---
def send_email(subject, html_body, text_body):
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "587"))
    user, pwd, to = os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"), os.getenv("EMAIL_TO")
    if not (user and pwd and to):
        sys.exit("Set SMTP_USER, SMTP_PASS and EMAIL_TO (see README).")
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, os.getenv("EMAIL_FROM", user), to
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
            s.login(user, pwd); s.sendmail(user, [t.strip() for t in to.split(",")], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            if os.getenv("SMTP_STARTTLS", "1") != "0":
                s.starttls(context=ctx)
            if os.getenv("SMTP_STARTTLS", "1") != "0":
                s.login(user, pwd)
            s.sendmail(user, [t.strip() for t in to.split(",")], msg.as_string())


# ------------------------------------------------------------------ MAIN ---
def load_demo():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_data.json")
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for r in json.load(open(p, encoding="utf-8")):
        r["when"] = now - dt.timedelta(hours=r.pop("hours_ago", 5))
        r.setdefault("biz", True); r.setdefault("summary", ""); r.setdefault("link", "https://example.com")
        out.append(r)
    return out, [("demo", "demo", len(out), None)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="email the digest")
    ap.add_argument("--demo", action="store_true", help="offline sample data")
    ap.add_argument("--check-feeds", action="store_true", help="test every feed and exit")
    ap.add_argument("--no-gnews", action="store_true", help="skip Google News supplement")
    ap.add_argument("--no-article-fetch", action="store_true", help="use RSS snippets only (shorter stories)")
    ap.add_argument("--out", default="output")
    a = ap.parse_args()

    if a.check_feeds:
        _, health = collect(use_gnews=not a.no_gnews)
        for src, url, n, err in health:
            print(f"{'OK  ' if not err else 'FAIL'} {src:15s} {n:4d} items  {url[:90]}" + (f"\n       {err}" if err else ""))
        return

    items, health = load_demo() if a.demo else collect(use_gnews=not a.no_gnews)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=WINDOW_HOURS)
    items = enrich(items, cutoff)
    if not items:
        sys.exit("No stories collected. Run --check-feeds to see which feeds are failing.")
    picks = select(cluster(items))
    if not a.demo and not a.no_article_fetch:
        elaborate(picks)
    body = render(picks, health, demo=a.demo)
    os.makedirs(a.out, exist_ok=True)
    fn = os.path.join(a.out, f"digest-{dt.datetime.now(get_tz()).strftime('%Y-%m-%d')}{'-demo' if a.demo else ''}.html")
    open(fn, "w", encoding="utf-8").write(f"<!doctype html><meta charset='utf-8'><body style='background:#fff'>{body}")
    print(f"Wrote {fn}  ({len(items)} stories after filtering)")
    if a.send:
        subj = f"News Sweep {dt.datetime.now(get_tz()).strftime('%d %b %Y')}: SEA, India, Japan, Korea, US"
        send_email(subj, body, render_text(picks))
        print("Email sent.")


if __name__ == "__main__":
    main()
