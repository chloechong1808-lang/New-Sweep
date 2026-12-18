# News Sweep

A daily email on Vietnam, Indonesia, Singapore, India, Japan, Korea and the US. It covers data centres, AI and how banks are responding.
Sources: CNA, BBC, Al Jazeera, NYT, SCMP, Times of India, Bloomberg.
No LLM, no paid API, no subscription. Python standard library only.

## What you get each day
- **Per country:** 3 stories. Slot 1 is a data-centre story, if one exists. Slots 2 and 3 are the top other stories, with banking, AI and markets ranked higher. If there is no data-centre story, the third slot goes to another top story.
- **Each story:** a topic sentence, then 2-3 supporting sentences, then links to every source that covered it.
- **Perspectives:** when 2+ sources cover the same story, it shows each outlet's headline. It flags "Sources frame this differently" when their tone (cautious vs positive) or lens (markets, policy, tech, society, geopolitics) differs.
- **Cross-border watch:** up to 4 stories on banks financing AI and data centres that did not fit in a country slot.

## How it works (no AI)
1. Pulls RSS feeds from the 7 outlets, plus Google News RSS searches restricted to those 7 domains. That fills gaps where an outlet has no public feed.
2. Tags each article with a country, and with data-centre / AI / banking keywords.
3. Groups articles about the same event using word-overlap (TF-IDF) matching.
4. Ranks stories. Coverage by more sources ranks highest, then banking and AI relevance, then recency. Sport and entertainment are penalised.
5. Writes the summary by picking the most informative sentences from the publishers' own RSS snippets.

## Set up (about 10 minutes, runs free on GitHub, laptop can be off)
1. Create a **private** GitHub repo and upload everything in this folder.
2. Get an email "app password". For Gmail: Google Account > Security > 2-Step Verification > App passwords.
   Your work email may block outside SMTP logins, so a personal address is easiest.
3. Repo > Settings > Secrets and variables > Actions > add these secrets:
   `SMTP_HOST` (smtp.gmail.com), `SMTP_PORT` (587), `SMTP_USER` (your address), `SMTP_PASS` (the app password), `EMAIL_TO` (where to send; commas for several).
4. Actions tab > "Daily news sweep" > **Run workflow** to test. After that it runs daily at 06:30 Singapore time. Change the cron line in `.github/workflows/daily.yml` to move it.

## Run on your own computer
```
python news_sweep.py --check-feeds   # DO THIS FIRST: shows which feeds work
python news_sweep.py                 # writes output/digest-DATE.html
python news_sweep.py --send          # also emails it (needs the 5 env vars above)
python news_sweep.py --demo          # layout preview with made-up sample headlines
```

## Things to know
- **Run `--check-feeds` once.** The feed URLs were written from memory and could not be tested live while this was built. Publishers change them. Fix a dead one in the `FEEDS` block at the top of the script. Google News covers most gaps meanwhile.
- **Paywalls:** Bloomberg and NYT feeds often give a headline and one line. Those stories show "headline-only". Open the link to read.
- **Tone and lens are keyword heuristics.** They tell you where to look for differing framings. They do not read nuance, so confirm in the articles before quoting to a client.
- **Tuning knobs** (env vars): `WINDOW_HOURS` (default 36), `CLUSTER_THRESHOLD` (default 0.30; lower merges more, higher splits more), `DIGEST_TZ`.
- Edit keyword lists (`DC_RX`, `FIN_RX`, `COUNTRY_RX`) at the top to add names you care about, such as specific sponsors or borrowers.
