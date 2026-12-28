# Dickens-Village

A self-hosted tracker for a Department 56 Dickens' Village collection: buildings, figures and accessories, where each piece is stored, its condition, the extras that go with it, and what it's worth. It also keeps a Holy Land Village collection, separately.

## Features

- **Villages:** Dickens' Village and the Holy Land Village are kept apart. The switch at the top of every page picks the village. The collection list, Storage, Catalog and Summary then show only that village. New pieces go in the chosen village, and a piece's form can move it to the other one. Each village has its own storage places and display spots, so both can have a "Tub 1". The lookup offers the village's own lists plus the General Village Accessories. Links between buildings and figures stay within a village. Exports cover both villages, with a village column. Everything entered before villages existed is in Dickens' Village.
- **Pieces** in three categories: Building, Figure / Person, Accessory / Decoration. Each piece records its item number, series, year introduced and year retired.
- **Storage places:** places can sit inside each other as deep as you need, for example Garage › Cabinet 2 › Drawer 3 › Spot B. Each place has a name and an optional type, shown before a short name ("Drawer" + "3" reads "Drawer 3"). Mark a place as a **display spot** (a table, shelf or mantel) to record where a piece goes when it's put out. Each piece has a place it's stored in and a display spot. Each extra (a light cord, say) can have its own place, or stay with its piece. The **Storage** page shows the whole tree with counts. Each place has its own page listing what belongs in it, what's inside the places within it, and which of those pieces are out on display. The collection list can filter by place, including the places inside it.
- **Tags and labels:** put QR labels and NFC tags on pieces, extras (a light cord's bag), storage places (a drawer, a spot, a foam insert) and display spots. Scanning or tapping one opens that page. See [Tags, QR labels and NFC tags](#tags-qr-labels-and-nfc-tags).
- **Current condition:** a grade (Mint → Damaged), condition notes, the date you last checked, and whether you have the original box and sleeve.
- **Extras:** any number per piece (light cord, bulb, sign…), each with its own quantity, condition and notes. The collection list can filter on "has extras."
- **Links** between a building and the figures and accessories that go with it.
- **Photos:** upload several at once, for your own pieces and as reference photos on catalog entries. Uploads are re-encoded to JPEG with their metadata (including GPS location) removed, and a small thumbnail is saved alongside. Catalog photos show in the lookup and on every piece linked to that entry.
- **Gallery:** photos show whole (never cropped). Tap one to open the full-screen viewer: swipe, use the arrow keys or the ‹ › buttons to move between photos, tap the photo to zoom, and download it from there. Give any photo a caption, and choose the order: drag photos on a computer, or use each photo's **Edit** buttons (Make cover, Earlier, Later). The first photo is the cover, shown in the collection list (and, for catalog photos, in the lookup).
- **3D scans:** attach GLB scans (from Polycam, Scaniverse, Luma and other apps) to a piece, then turn and zoom them in the page. Each file is checked to be a real glTF 2.0 model before it is stored. The viewer ([`<model-viewer>`](https://modelviewer.dev)) and its decoders are served by the app itself. The Docker image fetches them at build time; outside Docker, run `scripts/fetch_vendor.sh` once, which needs npm. Without them you can still upload and download scans. The phone app shows that a piece has scans but doesn't store them offline.
- **Measurements:** height, width and depth of each piece and of its box, in inches. Decimals or fractions both work (7.25, 7 1/4, 7¼), and eighths and sixteenths are kept exactly.
- **Purchase and value:** date, price paid, where you bought it, estimated value. The **Summary** page shows the totals. It also shows **Catalog progress**: how many of the village's lighted catalog pieces you own, retired and current, with a link to the ones you don't. Only the lighted list counts, not accessories. A set counts once, whether your piece is linked to the set or to one of its pieces. Amounts can be typed with a dot or a decimal comma (`12.50` or `12,50`, as some phone keypads type it); `1,250` is read as thousands, and anything ambiguous is refused rather than guessed.
- **US or Canadian dollars:** the **Settings** page picks the currency the whole site shows amounts in, and the exchange rate you want to use (typed in; nothing is fetched online). Each piece keeps the currency its price and value were entered in (the form has a picker, set to the site currency for new pieces), and amounts are converted only for display, so changing the currency or the rate never alters what you saved. A piece entered in the other currency shows both, e.g. "CA$62.10 (entered as US$45.00)". Without a rate, such amounts are shown as entered and kept out of converted totals. The catalog's original retail shows the published price for the chosen currency, or the other one, labelled, when the list has none. Pieces from before this setting existed are US dollars. The phone app shows each amount in the currency it was entered in.
- **Catalog lookup:** the Add-a-piece form has a lookup box. Type an item number (`56.65005`, `65005` or `5665005` all work) or part of a name, then pick the piece. Name, item number, category, series and years fill in, and the piece is linked to its catalog entry so its page shows the original retail price. Pieces that share a number are listed separately, each with its name and which list it came from. If you already have pieces in that village linked to an entry, the lookup shows how many (as the **Catalog** page does) and the form notes it; adding another copy is always allowed. The phone app does the same.
- Search, filters, sorting and paging on the collection list. An item number can be typed with or without its dot (`56.58351`, `5658351` or `56-58351`), on the website and in the phone app.

## Reference catalog

`data/catalog/dickens_village_2025.csv` holds Department 56's 2025 Dickens' Village checklists: 399 lighted pieces and 361 accessories, including the individual pieces of sets. `data/catalog/general_village_accessories_2021.csv` holds the 2021 General Village Accessories checklist (1,189 entries: snow, lamps, trees, fences, lights and the like). `data/catalog/holy_land.csv` holds the Holy Land collection checklists: 17 lighted pieces (series Little Town Of Bethlehem, The Easter Story and Parables Of Jesus) and 27 resin accessories. Each list belongs to a village (`LIST_VILLAGES` in `app/catalog.py`); the General Village Accessories belong to both. Browse them from the **Catalog** tab, where each entry has its own page with your reference photos, the pieces you own that are linked to it, and an "Add to my collection" button. The Catalog tab's **Show** choice lists every entry, only those linked to pieces you own, or the village's lighted pieces you don't own yet, and a set's row says how many of its pieces you own. It loads into the database on every start (`python -m app.catalog sync`). Loading is an upsert, so it is safe to repeat, and corrections to the CSV take effect on the next restart. An entry removed from the CSV is not deleted, because pieces and photos may belong to it: it disappears from the lookup and search, and its page says it's no longer in the reference lists. If it comes back in a later CSV, it is listed again. Lighted pieces fill in as Building and accessories as Accessory; change the category on the form when a piece is a figure.

Problems in the source PDFs, such as a retirement year printed as 2917 or one item number used for two pieces, are listed in each list's `*_source_issues.txt` file next to its CSV. The impossible years were left blank rather than guessed. Spelling is kept as printed. The General Village Accessories PDF lists about 40 pieces twice with the same years and prices; each is listed once, and the issues file names them. `scripts/catalog/` has the scripts that built the CSV from the PDFs.

## Stack

Python 3.13 and Flask, with server-rendered HTML and no JavaScript. Data lives in MySQL 8.4 (PyMySQL driver, plain-SQL migrations). It runs under gunicorn in Docker. All configuration comes from environment variables.

## Install (Docker Compose: Linux, Unraid, or a cloud VM)

1. Copy the example config: `cp .env.example .env`
2. Fill in `APP_PORT`, `DB_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `SECRET_KEY` and `ADMIN_USERNAME` in `.env`. Generate the secret key with:
   `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
3. Build the image and create your password hash:
   ```sh
   docker compose build
   docker compose run --rm --no-deps app python -m app.hashpw
   ```
   Paste the printed `ADMIN_PASSWORD_HASH='…'` line into `.env`. Keep the single quotes, because the hash contains `$`.
4. Start the app: `docker compose up -d`. Then open `http://<server>:<APP_PORT>`.

On startup the app applies any pending database migrations, then starts the web server. The database is not published on any host port. The web server runs `GUNICORN_WORKERS` processes (default 2) with `GUNICORN_THREADS` threads each (default 4), so a slow upload never blocks the rest of the site.

### Unraid

To keep data in appdata, set these in `.env`:
```
UPLOADS_PATH=/mnt/user/appdata/dickens-village/uploads
APP_UID=99
APP_GID=100
```
Create the folder and give it to `nobody:users` (`chown 99:100`), then rebuild with `docker compose up -d --build`. MySQL data stays in the `db_data` named volume. To keep it in appdata as well, create `docker-compose.override.yml` next to `docker-compose.yml`. Compose reads that file automatically:
```yaml
services:
  db:
    volumes:
      - /mnt/user/appdata/dickens-village/mysql:/var/lib/mysql
```
Don't edit `docker-compose.yml` itself, because changing a tracked file stops [automatic updates](#automatic-updates-at-night). The override file isn't tracked.

### Using it on your phone

The tracker is an installable web app (PWA). Open it in your phone's browser over **HTTPS**, then:

- **iPhone (Safari):** Share → *Add to Home Screen*.
- **Android (Chrome):** menu → *Install app* (or *Add to Home screen*).

It opens full-screen with its own icon. Phones only allow installing, and the service worker only runs, on an `https://` address, so serve it through your reverse proxy (see below). Over plain `http://` the home-screen icon still works, but as a shortcut to the website rather than an installed app.

The pages adapt to small screens: the menu collapses, lists become cards, and photo forms have a **Take a photo** button that opens the camera.

#### Working offline

The **Phone app** (menu → *Phone app*, or `/app`) keeps a copy of your collection and the catalog on the phone. If the server can't be reached, any page you open goes to the phone app instead. Offline you can:

- browse and search your pieces, in the village chosen at the top of the list (the phone remembers its own choice);
- add pieces (to that village), including filling them in from the catalog, and pick their storage place and display spot (new places are added on the full site);
- edit pieces and extras, and add extras;
- take or attach photos (they're shrunk to 2000 pixels on the long side, the size the server keeps, so they take less space on the phone and upload faster). A photo the server refused can be tried again from **Needs attention**.
- add or change photo captions (**Edit caption** under a photo), including on photos still waiting to upload. If a caption was also changed somewhere else, you choose which to keep under **Needs attention**.

Changes are saved on the phone, and the pill at the top shows how many are waiting. They sync automatically when you're back online; tap the pill to sync right away. Browsing the website online also keeps the phone's copy up to date.

If the same field was changed on the phone and somewhere else, that piece is held and listed under **Needs attention**. There you choose which value to keep for each field. Changes to different fields are combined automatically. Deleting pieces and managing links between buildings and figures stay on the full site.

Logins last 30 days. If yours expires while you're offline, your changes stay on the phone and sync after you log in again. **Logging out erases the phone's copy**, and the app warns you first if anything hasn't synced. Logging out needs a connection; offline, nothing is erased. The bottom of the phone app's list has its own **Log out** button and **Erase this phone's copy**, which keeps you logged in.

### HTTPS and reverse proxies

If you expose the app beyond your home network, put it behind a reverse proxy with HTTPS. Then set `COOKIE_SECURE=true` and `TRUSTED_PROXIES=1`. Login throttling is tracked per worker process, so add rate limiting at the proxy if the app is reachable from the internet.

### AWS

The same image runs on ECS or EC2. It needs MySQL 8.0.19 or newer (the catalog import uses the `INSERT … AS new` syntax). Point `DB_HOST`, `DB_NAME`, `DB_USER` and `DB_PASSWORD` at an RDS MySQL 8 instance, and mount persistent storage (e.g. EFS) at `/data/uploads`. Photos are stored on disk only. S3 storage is not implemented.

## Updating

By hand, from the folder with `docker-compose.yml`:
```sh
scripts/backup.sh /path/to/backups
git pull --ff-only
docker compose up -d --build
```
Pending migrations run when the app starts.

### Automatic updates at night

`scripts/update.sh` moves a git clone to the newest commit on `main`, but only after every GitHub check on that commit has passed: the Python, browser and JavaScript tests and the Docker build. Run it every night, for example at 3 AM:

- **Unraid:** in the User Scripts plugin, add a script with this line and set its schedule to Custom, `0 3 * * *`:
  ```sh
  KEEP=14 /mnt/user/appdata/dickens-village/scripts/update.sh /mnt/user/backups/dickens-village >> /mnt/user/backups/dickens-village/update.log 2>&1
  ```
  The `>> … update.log` part keeps the log in a file on the array, so that folder must already exist. Leave it off to see the output in User Scripts instead.
- **Other Linux hosts:** add a cron line (`crontab -e`) for a user that can run `docker compose`:
  ```
  0 3 * * * KEEP=14 /path/to/dickens-village/scripts/update.sh /path/to/backups >> /path/to/dickens-update.log 2>&1
  ```

Each run:
1. does nothing if `main` on GitHub has no new commits. It also waits if the newest commit's checks are still running, failed or haven't started, and tries again on the next run.
2. refuses to update, and says why, in any of these cases:
   - the clone is not on `main`
   - a tracked file was edited by hand, such as `docker-compose.yml`. Your `.env` and `docker-compose.override.yml` aren't tracked, so they don't count.
   - the clone has commits that aren't on GitHub
3. backs up with `scripts/backup.sh` into the folder you give it (default: `backups/` in the clone). If the backup fails, nothing is changed.
4. pulls the new commit, rebuilds the image and restarts the app. If the build fails, it puts the old code back, and the running app is never touched.
5. waits about 5 minutes for the app's `/healthz` to answer. If it doesn't answer, the script rebuilds and restarts the previous version. A version that was rolled back isn't tried again; the next newer one is. To retry it anyway, remove `.git/dickens-update.rolled-back` from the clone.

A rollback doesn't undo changes the new version made to the database. To go all the way back, restore the backup named in the log (see [Backups](#backups)).

A run can be stopped after it starts changing the code, for example by Ctrl-C or a shutdown. The clone and the running app may then be on different versions. When that happens, every later run stops and says what to check, until you remove `.git/dickens-update.unfinished`.

Each line the script writes starts with the date and time. The output of `docker compose build` in between doesn't. The script exits with 1 when something needs your attention, and with 0 otherwise.

The host needs `git`, `curl` and Docker Compose. GitHub is asked about the checks without a token, so the clone must come from a public repository. Settings are environment variables:
- `UPDATE_BRANCH`: the branch to follow (default `main`)
- `UPDATE_GITHUB_REPO`: `owner/name` (default: read from the `origin` remote)
- `UPDATE_HEALTH_TIMEOUT`: seconds to wait for the app (default 300)
- `KEEP`: passed on to `backup.sh`
- `DOCKER_COMPOSE`: the compose command

If you also run `backup.sh` from cron, give it a different time.

Each update leaves the previous image behind, untagged. `docker image prune` removes it, along with every other untagged image on the host.

## Tags, QR labels and NFC tags

A tag is a QR label, an NFC tag, or both, holding a link such as `https://village.example.com/t/K7Q2XM9P`. Opening the link shows whatever the tag is on: a piece, an extra (it opens the piece, at that extra), or a storage place. A piece or place can have several tags, for example one on the building and one on its foam insert.

- **Add a tag:** use the **Tags and labels** section on a piece's page, a place's page, or an extra's Edit page. Give a tag a note saying where it's stuck ("Foam insert") on its own page, from the **Tags** menu.
- **Print labels:** press **Print label** (or **Print all labels**). Choose the label size: 2.25 × 1.25, 2 × 1, 1.5 × 1, 1 × 1, 4 × 2, 4 × 6 inches, or any other size from 0.75 to 8 inches. Each label shows the QR code, the name, the item number or place, and the 8-character code. A 1 × 1 label has room for the QR code and the code only. In the print dialog, choose your label printer (for example a Rollo), set the paper size to the label size, margins to none and scale to 100%. Each label prints on its own page.
- **Write an NFC tag:** in Chrome on Android, over HTTPS, press **Write NFC tag** and hold a blank NFC sticker (NTAG213 or larger) against the back of the phone. Phones need NFC turned on. iPhones can read these tags but a web page can't write them: press **Copy link**, then write the link as a URL record with an app such as NFC Tools.
- **Blank tags:** on the **Tags** page, make up to 100 blank tags at once and print their labels to stick on ahead of time. Opening a blank tag's link lets you choose what it's on. You can also type its code into a piece's or place's **Tags and labels** section.
- **Reuse a tag:** move it to something else, or make it blank, from its page. Deleting a piece, extra or place leaves its tags blank. Deleting a tag makes its label stop working.

Set `PUBLIC_BASE_URL` in `.env` to the address your phone uses, such as your HTTPS reverse-proxy address. Labels then always carry that address, however you opened the site to print them. Without it, labels use the address the page was opened at. A tag only stores the link, so the server address must stay the same: changing it means reprinting labels and rewriting NFC tags. Opening a tag needs you to be logged in. On an iPhone, the Camera app opens QR links in Safari, which keeps its own login separate from the installed app.

## Exporting your collection

The **Summary** page has download links for:
- **Pieces (CSV)** and **Extras (CSV)**: one row per piece or extra, for Excel, Numbers or Google Sheets. Cells that a spreadsheet would treat as a formula start with `'`.
- **Everything (JSON)**: pieces with their extras, links, photos (with captions, in order) and scans, plus every storage place and tag.
- **Photos and 3D scans (zip)**: every photo and scan at full size, in a folder per piece (and per catalog entry for reference photos), plus the files above. It is streamed, so it can be large without using much memory on the server.

### Insurance inventory

**Summary › Open a printable inventory** (`/inventory`) lists every piece in the village with its cover photo, item number, condition, box and sleeve, storage place, purchase details and estimated value, with the totals and the date it was prepared. Filters narrow it to a category, a storage place (and the places inside it), pieces with an estimated value, or widen it to all villages. **Print or save as PDF** opens the browser's print dialog; the printout leaves out the site menu and the filters, repeats the column headings on each page and never splits a piece across pages. Nothing is saved: the page is built from your current data each time.

Pieces and extras include `storage_path` (and pieces `display_path`), the full place path as text, for example "Garage › Cabinet 2 › Drawer 3". These are copies for you to keep or use elsewhere; for a restorable backup, see below.

## Backups

From the folder with `docker-compose.yml`, while the app is running:
```sh
scripts/backup.sh /path/to/backups
```
Each run writes `dickens-backup-YYYYMMDD-HHMMSS/` with `database.sql.gz` (a consistent `mysqldump`), `uploads.tar.gz` (every photo and scan) and `SHA256SUMS`. Both archives are checked before the script reports success, and the folder is readable by you only. Set `KEEP=14` to also delete all but the 14 newest backups in that folder. To run it every night, add it to cron (on Unraid, the User Scripts plugin), for example `cd /mnt/user/appdata/dickens-village && KEEP=14 scripts/backup.sh /mnt/user/backups/dickens-village`.

To restore one, which **replaces** the current data (replace `BACKUP` with the backup's folder, and paste the block as a whole):
```sh
gzip -t BACKUP/database.sql.gz BACKUP/uploads.tar.gz &&
gunzip -c BACKUP/database.sql.gz > BACKUP/database.sql &&
docker compose stop app &&
docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" exec mysql -u"$MYSQL_USER" -e "DROP DATABASE \`$MYSQL_DATABASE\`; CREATE DATABASE \`$MYSQL_DATABASE\`"' &&
docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"' < BACKUP/database.sql &&
docker compose run --rm -T --no-deps --entrypoint tar app -xzf - -C /data/uploads < BACKUP/uploads.tar.gz &&
docker compose start app &&
rm BACKUP/database.sql
```
Each step runs only if the one before it worked. The first two check that the backup isn't damaged and unpack the database next to it (`database.sql`, removed at the end). Only then is the app stopped. The fourth deletes the app's database and makes an empty one: otherwise tables added after the backup was made, such as the tags table, would keep their newer contents. If a later step fails, the app stays stopped and the backup itself is untouched: fix the cause and paste the block again.

On AWS with RDS, run `mysqldump --single-transaction` against the RDS endpoint and back up the EFS uploads folder (or use RDS snapshots and AWS Backup).

## Tidying the upload folder

If the server stops in the middle of saving or deleting a photo or scan, a file can be left in the upload folder that nothing refers to. To list such files, and any files the database expects but can't find:
```sh
docker compose run --rm app python -m app.uploads status
```
To delete the orphaned files it lists, run `python -m app.uploads clean --yes` the same way. Only files named the way the app names them are considered, files changed in the last hour are skipped (an upload may be in progress), and nothing else in the folder is touched.

Photos uploaded before the gallery update have smaller (320 px) thumbnails, which look soft in the larger gallery. To rebuild them at 480 px from the stored photos (safe while the app is running, and safe to repeat):
```sh
docker compose run --rm app python -m app.uploads thumbs --yes
```
Leave off `--yes` to only count them. Browsers may show the old thumbnail for up to an hour, and the phone app's offline copy for up to a week, until their caches refresh.

## Migrations

```sh
docker compose run --rm app python -m app.migrate status
docker compose run --rm app python -m app.migrate up
docker compose run --rm app python -m app.migrate down --yes   # rolls back the latest migration
```
Each migration is a pair of files in `migrations/`. Every up migration is idempotent. `0001_initial.down.sql` drops every table, so back up before running it.

`0009_storage_places` turns the old Location / Tub / Tray values into storage places. Each piece's non-blank values become a path, and tubs and trays get the types "Tub" and "Tray", so they read as before. For example, Basement, 3, Top becomes Basement › Tub 3 › Tray Top. Values that differ only in capitals ("attic", "Attic") become one place. The Location, Tub and Tray columns are kept, and the app keeps them equal to the first three levels of each piece's place. That way the CSV and JSON exports, old `/items?storage_tub=…` links and phone app copies from before the update keep working. An edit to Tub sent by an older phone app moves the piece to that place, creating it if needed. Rolling this migration back keeps those three levels. It loses deeper levels, place types and notes, display spots, and where extras are stored.

## Tests

GitHub Actions (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`. It runs the Python tests against a real MySQL 8.4 (and fails if the integration tests were skipped), validates the catalog CSV, starts the app against MySQL and drives it with Playwright (desktop and phone-sized browsers, including offline editing and sync), runs the JavaScript tests, and builds the Docker images. The browser tests need the server's `MAX_UPLOAD_MB` set to 2. To run the same checks locally:

```sh
pip install -r requirements-dev.txt
python -m pytest                                          # unit tests, no database needed
node --test tests/js/catalog_lookup.test.js tests/js/offline_model.test.mjs   # browser scripts (Node 18+)
# Browser end-to-end tests (Playwright) against a running server with a throwaway database:
pip install -r requirements-e2e.txt && python -m playwright install chromium
E2E_BASE_URL=http://localhost:8000 E2E_USERNAME=admin E2E_PASSWORD=... python -m pytest tests/e2e
docker compose -f docker-compose.test.yml run --rm tests  # everything, including MySQL integration tests
docker compose -f docker-compose.test.yml down -v
```
