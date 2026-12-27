# Private site: your phone, anywhere, PC on or off

After each daily run the PC builds a private copy of the site and uploads it
straight to Cloudflare Pages. It adds what the public demo never has: the text of
free articles, library links, taste-profile matches, and feedback and follow
buttons. Cloudflare Access asks for a sign-in before anything is served. The
GitHub Pages demo stays as the public backup.

Private data goes from this PC to Cloudflare only. It never goes through GitHub.

Do the steps in order: the site holds nothing private until the login is proven.
Commands are PowerShell, run from the project folder. Never paste a password,
card number or token into a chat.

## 1. Your Cloudflare account (you)

1. **Turn on two-factor sign-in:** dashboard, then your profile, then
   Authentication.
2. **Zero Trust:** open Zero Trust in the dashboard. If it asks you to choose a
   plan, choose **Free** ($0). Cloudflare may ask for a card even for the free
   plan.
3. **Second sign-in method:** Zero Trust, then Settings, then Authentication,
   then Login methods. Keep **One-time PIN** and add **Google** or **GitHub**, so
   an email problem can't lock you out.

## 2. API token (you)

Profile, then **API Tokens**, then **Create Token**, then **Custom token**:

| Permission | Level | Why |
|---|---|---|
| Account, Cloudflare Pages | Edit | upload and delete deployments |
| Account, D1 | Edit | the table where taps wait |
| Account, Account Analytics | Read | the 80% limit warnings |

- **Account Resources:** include only your account.
- **TTL:** leave the dates empty, so the token does not expire.

Cloudflare can't narrow a token to a single Pages project or database: it can
reach every Pages project and D1 database in this account. Never use the Global
API Key.

Copy `.env.example`'s Cloudflare block into `.env` and fill in
`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` (shown on the Workers & Pages
page) and `CF_PAGES_PROJECT` (a name such as `signal-harvester-yourname`; it
becomes the address `<name>.pages.dev`).

## 3. Create the project and database (once)

Install the pinned uploader:

```powershell
cd cloudflare; npm ci; cd ..
```

These create things in your Cloudflare account. Each one reads the token from the
variables set here, for this window only:

```powershell
Get-Content .env | Where-Object { $_ -match '^(CLOUDFLARE_API_TOKEN|CLOUDFLARE_ACCOUNT_ID)=' } | ForEach-Object { $k, $v = $_ -split '=', 2; Set-Item "env:$k" $v }
```

```powershell
node cloudflare\node_modules\wrangler\bin\wrangler.js pages project create <name> --production-branch main
```

```powershell
node cloudflare\node_modules\wrangler\bin\wrangler.js d1 create signal-harvester-taps
```

Put the printed `database_id` in `.env` as `CF_D1_DATABASE_ID`, then create the
table:

```powershell
node cloudflare\node_modules\wrangler\bin\wrangler.js d1 execute signal-harvester-taps --remote --file cloudflare\schema.sql
```

Upload an empty page, so the project has something to put a login on:

```powershell
.venv\Scripts\python.exe -m harvester private-deploy --placeholder
```

If Cloudflare gave the project a different address than `<name>.pages.dev`, set
`CF_PAGES_HOST` to it in `.env`.

## 4. The login (you)

Access must cover **both** `<name>.pages.dev` and `*.<name>.pages.dev` (every
upload also gets its own address).

1. Workers & Pages, your project, **Settings**, **Enable access policy**. This
   protects the preview addresses only.
2. Select **Manage** on that policy, then **Configure** the application. Add a
   second public hostname so the app covers both `*` and no subdomain.
3. If the dashboard won't take both in one app: delete the `*` from the
   subdomain, save, then go back to the project and enable the access policy
   again. You now have two apps; give both the same settings below.

Settings for the app (or both):

- **Policy "Owner":** action Allow, include Emails: your email and a backup email.
- **Policy "PC":** action **Service Auth**, include the service token below.
- **Session duration:** 30 days (set it on the application and the policy).
- **Login methods:** One-time PIN and your second method.

**Service token** (how the PC reads your taps): Zero Trust, Access, Service
credentials, Service tokens, Create. Choose **Non-expiring**. Put its Client ID
and Client Secret in `.env` as `CF_ACCESS_CLIENT_ID` and
`CF_ACCESS_CLIENT_SECRET`. The secret is shown once.

Then set in `.env`:

- `CF_ACCESS_TEAM_DOMAIN`: `<team>.cloudflareaccess.com`
- `CF_ACCESS_AUD`: the application's **AUD tag** (under Additional settings). With
  two apps, both tags separated by a comma.

## 5. Prove the login, then upload

Every line must say `asks for login`:

```powershell
.venv\Scripts\python.exe -m harvester private-check
```

Open `https://<name>.pages.dev` in a private browser window too: you should get
the Cloudflare sign-in page, not the site.

Then upload. It checks the login again before sending anything, and afterwards:

```powershell
.venv\Scripts\python.exe -m harvester private-deploy
```

On the phone, open the address, sign in once, and use **Add to Home Screen**.

## What happens each day

`publish.cmd` pulls your taps, runs the pipeline, pushes the public demo's data,
then uploads the private site. You get an ntfy alert when:

- the upload fails twice (the site keeps the previous day's stories);
- any address serves something other than the login. The PC then uploads an empty
  page over the site and deletes the exposed deployments;
- usage passes 80% of a free-plan limit.

## Fixtures and scores (optional)

Cards under **Your teams** for the followed football clubs, the Lakers, the 49ers
and Formula 1. Off unless `scores.enabled` is `true` in the profile.

1. Make two free accounts: [football-data.org](https://www.football-data.org/client/register)
   and [BALLDONTLIE](https://www.balldontlie.io). Neither free plan needs a card;
   stop if one asks. F1 comes from Jolpica and needs no account.
2. Put each key in `.env` as `FOOTBALL_DATA_API_KEY` and `BALLDONTLIE_API_KEY`.
3. Give the site the same two, for live scores. Each command asks for the value:

   ```powershell
   node cloudflare\node_modules\wrangler\bin\wrangler.js pages secret put FOOTBALL_DATA_API_KEY --project-name <name>
   ```

   ```powershell
   node cloudflare\node_modules\wrangler\bin\wrangler.js pages secret put BALLDONTLIE_API_KEY --project-name <name>
   ```

4. Check them, then set `scores.enabled: true`:

   ```powershell
   .venv\Scripts\python.exe -m harvester scores-check
   ```

The PC fetches fixtures and results each morning. The site's `/api/scores`
function fills in the rest, asking one source at most once every 5 minutes:

- while a followed team plays;
- after a match whose final result nobody has read yet, when the app is opened or
  brought back, until 24 hours after kick-off. Live matches go first.

It keeps the answers in the D1 database, in a table it creates itself.

Terms: all three are for personal, non-commercial use here, and the scores stay on
the private site. football-data.org's free scores are delayed and its terms require
the credit shown on the cards; Jolpica's data is CC BY-NC-SA 4.0 and is credited.

## House trades (optional)

Stock trades that House members reported, on the private site only, each linked to the filing. Off unless `house_trades.enabled` is `true` in the profile. The source is the House Clerk's own
index and report PDFs; no key is needed. Reading the PDFs needs poppler's `pdftotext` 22 or newer (for
example `winget install oschwartz10612.Poppler`); set `house_trades.pdftotext` if it isn't found. The law
(5 U.S.C. §13107) bars commercial use of these reports, so publishing to the public site refuses them.

To try the read once without touching the site or what has already been read:

```powershell
.venv\Scripts\python.exe -m harvester house-check
```

## Senate and executive-branch trades (optional)

The same list can add two sources, each with its own switch (`senate_trades.enabled`, `oge_trades.enabled`).

**Senate.** Senators' periodic transaction reports, read from the Senate's own disclosure site. Electronic
reports are read line by line; paper and scanned ones are only linked. The site refuses ordinary programs, so
the requests are made like a browser's with `curl_cffi` (`pip install -e .[markets]`), at most one every 2
seconds, stopping for the night on a refusal. It asks visitors to tick that they understand the reports may
not be used for an unlawful or commercial purpose, to set a credit rating, or to solicit money; the read
ticks it for you.

**Executive branch.** Trades from [Open Cabinet](https://open-cabinet.org)'s published data files
([MIT](https://github.com/tbrown034/open-cabinet); it asks for credit and a link, shown wherever the data
is), which reads the Office of Government Ethics filings, the President's scanned ones too. Asked for at
most once a day, only what changed, never its `/api/` addresses. Only periodic (278-T) rows it marks
`checked`, `human_verified` or `two_models_agree` are used, each field validated; bad rows are dropped and
counted in the log. A `two_models_agree` line (two models read the same values, another check disagreed)
says "Read by two systems, not fully confirmed". A file that is missing, has changed shape or has shrunk by
more than a tenth leaves the last good copy, and the page shows the day of the data. Every trade links to its
OGE PDF. It is second-hand data kept by one person: check the PDF before relying on a line.

Many listed companies are filed without a ticker. Such a stock takes the one the file gives the same company
name elsewhere; or the one on the SEC's company list (as Open Cabinet's repository keeps it) when the name,
without legal suffixes and share-class words, is exactly one company there; or one from a short reviewed alias
table in `harvester/disclosures/cabinet.py`, for names a report cuts short. No fuzzy matching. Rows that Open
Cabinet labels private are not looked up in the SEC list.

Publishing to the public site refuses these files.

## Top traders

Markets opens with a short block: the latest large trades of the people who traded the most, companies that
several members traded, and a way to the full ranking. A total is the bottom of each reported range, added up
over the trades of the last 6 months, so it is "at least". Exchanges and lines with no amount add nothing.

Only shares, options and funds bought on a market count (`harvester/disclosures/market.py`): not government
securities or bonds, asset-backed securities, structured notes, private stock, partnerships, property or
crypto, nor a line whose type is neither given nor shown by a ticker. What isn't counted stays on the person's
screen, marked with why.

The President is pinned above the ten and not ranked with Congress; only what one report says about one
company, adding to `president_min` or more, is listed. Other executive-branch officials are found under "All
filings" and come forward only with "Always show". "Always show" and "Hide" reach your other devices after the
next morning run. The number of people, the window and the limits are under `top_traders` in the profile.

The first six months of House and Senate reports are read a little each night (`lookback_days: 184`); until
that is done the page says how far back its totals go.

## Company insiders and big funds (optional)

Two more tabs beside Congress, on the private site only, each with its own switch (`company_insiders.enabled`,
`big_funds.enabled`). Both need free keys in `.env`, never in the profile: `FORM4API_KEY`
([Form4API](https://www.form4api.com)) and `EQUIBLES_API_KEY` ([Equibles](https://equibles.com)). What was read is
kept in `output/insiders/` and `output/funds/`, so a night a source is down shows the last good copy with its date.
The readers stop themselves at 100 Form4API and 40 Equibles requests a day.

**Insiders.** Large open-market purchases and sales by officers, directors and large holders, from SEC Form 4
filings, each linked to the filing. A firm is labelled as a firm. A sale says "no advance plan" only where Equibles
confirmed it. What one person both bought and sold at the same price on the same day is left out: that is shares
moving between their own holdings. The newest day's lines share the block on Markets with Congress.

**Funds.** What the funds listed under `big_funds.funds` bought, added to, cut and sold in their last 13F. A fund
takes `compact: true` when it changes hundreds of positions. A fund that has not filed is said so. Markets shows
one line in the week a new quarter arrives.

`publish` refuses `insiders.json` and `funds.json`, so neither reaches the public site.

## Related stories (optional)

With `related.enabled: true`, `private-deploy` matches stories by meaning with the CPU
embedding model in `embeddings` and writes `data/related.json`: up to 5 related stories
on each story page, and the "Because you read" line in For You. It runs on the processor,
keeps its vectors in `output/related/vectors.db`, and stops after 100 seconds; if it
can't finish, the site uploads without the lists and the next run carries on.

Fill it once by hand before the first upload (a few minutes; safe to stop and run again):

```powershell
.venv\Scripts\python.exe -m harvester related-fill
```

What you read stays on each device, in the browser's storage. "Less like this" removes a
story from it and "Reset learning" in Settings clears it. To switch the whole thing off,
set `related.enabled: false` and upload again.

## One event, one story (optional, off)

The app shows several reports of one event as one story. Without this switch it joins
them by shared words, in the pipeline and again in the app. With `events.enabled: true`,
`private-deploy` does it once: as soon as Related stories has made its vectors, it
groups the week's reports and writes the result into the cards. The related lists are made
after that, from these events, so a story never lists a report of its own event. It
compares meaning and shared words, and asks for more the further apart two reports were
published, so a next step of a story stays apart. Two groups are joined when their reports
are at least `events.floor` alike on average and most of them share a name or a number.

It needs `related.enabled: true`, starts no server and stops after 20 seconds. If it
can't finish, the cards are left alone and the app groups them itself, as it does for the
public demo, older months and an edition saved before the switch.

`scripts/event_pairs.py` measures it against today's grouping on story pairs labelled by
hand. Run it with the switch off, after a normal upload:

```powershell
.venv\Scripts\python.exe scripts\event_pairs.py pool    # picks 150 pairs
.venv\Scripts\python.exe scripts\event_pairs.py label   # asks you about each one
.venv\Scripts\python.exe scripts\event_pairs.py score --final
```

Switch it on only when that says PASS: at most 1 in 20 joins wrong, and at least as many
repeats found as today. It passed narrowly once: on 122 labelled pairs from the public
demo's stories of December 11 to 17, 2026, 3 of its 70 joins were wrong and it found 67
of 81 repeats; the app's own grouping had 31 of 98 wrong and found 67. Claude labelled
those pairs, and nobody has checked them.

## Previous coverage (optional)

With `previous.enabled: true`, `private-deploy` adds up to 3 older Critical or Notable
stories to each story page, writing `data/previous.json`. An older story has to be more
than a week old, close in meaning and share a name; a country or other broad name alone
needs a much closer match. It runs after related stories, on the processor, and stops
after 40 seconds; if it can't finish, the site uploads without the section and the next
run carries on.

The older stories are kept for a year in `output/related/archive.db`, including ones the
story database has since deleted, so keep it in the backup.

The same file keeps Background stories about your follows for a year; unfollowing does not
delete them. Their text is saved on every upload and by `previous-fill`, even if the model
fails; a missing vector is made on a later run.

**In search.** Stories in this file that the database has deleted stay searchable on the
private site. They go up as `data/older/`, one file a month, read only when a search goes
past the last 7 days. Muted ones are left out unless Critical, no other list or count
includes them (a saved one stays on the Saved screen), and publishing to the public site
refuses them. If the file can't be read, the upload goes on without them.

Search lists the stories with every word first. When fewer than five have them all, up to
20 with only some of the words follow, rarer words counting for more.

Fill it once by hand before the first upload (about 10 minutes; safe to stop and run
again):

```powershell
.venv\Scripts\python.exe -m harvester previous-fill
```

To switch it off, set `previous.enabled: false` and upload again.

## If something goes wrong

- **"Sign in again" in the app:** your 30 days are up. Tap it.
- **Locked out:** in the Cloudflare dashboard, edit the app's Allow policy. Your
  two-factor sign-in to Cloudflare is the way back in.
- **Lost phone:** Zero Trust, Settings, Authentication: revoke sessions, and
  remove the phone from your email account.
- **Leaked token:** delete it in the dashboard and make a new one.
- **Turn the private site off:** delete the Pages project, and remove the `CF_`
  and `CLOUDFLARE_` lines from `.env`.

Block keys from ever being committed (once per clone):

```powershell
git config core.hooksPath .githooks
```

## Followed stories

"Follow this story" on a story page keeps one line a day about a name (at most 20 stories). Old articles are deleted
after a few weeks, so each upload copies the matching days into `followed-stories.json` in the profile's output folder
(`output/daily-briefing/`), separate from the database. Stopping a story removes it from that file.

- **Missing:** rebuilt from the stories still in the database, so days older than the clean-up are gone.
- **Damaged:** the previous copy (`followed-stories.bak`) is used and the bad file is kept as `*.corrupt-<time>.json`.
- A failure here never stops the upload. The file is private: the public demo never has it.

Release note: the story taps need the updated functions, which go up with the next private-site upload. No D1 change.

