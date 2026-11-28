#!/usr/bin/env python3
"""
sync-galleries.py -- make the published site match the photo folders.

    tools/sync-galleries.py              # regenerate + build locally, then STOP
    tools/sync-galleries.py --publish    # same, then commit, push and verify live

Source of truth: one folder per series under
    ~/Pictures/Photos_Antoine/JCfoto/<Folder Name>/
The FOLDER NAME is the gallery's display title; its URL slug is derived from
it (accents and spaces removed). Add a series = add a folder. Add photos =
drop them in the folder. Remove a series = delete the folder. Then run this.

Folders whose name starts with "_" or "." are ignored (use "_archive" names
for sets you want to keep around but not publish).

Order on the site: series already published keep their current order; newly
discovered folders are appended at the bottom (oldest folder first).

Nothing is pushed unless you pass --publish.
"""
import os, re, sys, shutil, subprocess, unicodedata, time, json, urllib.request

HOME       = os.path.expanduser("~")
SOURCE     = os.environ.get("JCFOTO_SOURCE", f"{HOME}/Pictures/Photos_Antoine/JCfoto")
REPO       = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MKWEB      = os.path.join(REPO, "tools", "mkweb.sh")
OVERVIEW   = os.path.join(REPO, "_data", "galleries", "overview.yml")
DATA_DIR   = os.path.join(REPO, "_data", "galleries")
ASSET_DIR  = os.path.join(REPO, "assets", "photography")
PAGE_DIR   = os.path.join(REPO, "photography")
API        = "https://api.github.com/repos/bonantine/JCfoto"
LIVE       = "https://bonantine.github.io/JCfoto"
IMG_EXT    = (".jpg", ".jpeg", ".png")

def die(msg): sys.exit(f"sync: {msg}")
def note(msg=""): print(msg, flush=True)

def slugify(name):
    name = name.translate(str.maketrans({
        "œ":"oe","Œ":"oe","æ":"ae","Æ":"ae","ß":"ss","ø":"o","Ø":"o","ð":"d","þ":"th"}))
    name = "".join(c for c in unicodedata.normalize("NFKD", name)
                    if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

def has_image(d):
    return any(f.lower().endswith(IMG_EXT) for f in os.listdir(d))

def discover():
    """Return list of (slug, title, path), plus dict slug->... ; dies on clashes."""
    out = {}
    for entry in sorted(os.listdir(SOURCE)):
        if entry.startswith(("_", ".")):
            continue
        path = os.path.join(SOURCE, entry)
        if not os.path.isdir(path):
            continue
        if not has_image(path):
            note(f"skip (no images): {entry}"); continue
        slug = slugify(entry)
        if not slug:
            die(f"folder '{entry}' produces an empty slug")
        if slug in out:
            die(f"slug clash: '{entry}' and '{out[slug][0]}' both map to '{slug}'")
        out[slug] = (entry, path)
    if not out:
        die(f"no series folders with images under {SOURCE}")
    return out

def existing_order():
    if not os.path.exists(OVERVIEW):
        return []
    text = open(OVERVIEW, encoding="utf-8").read()
    return re.findall(r"^\s*directory:\s*(\S+)\s*$", text, re.M)

def landscape_preview(slug):
    """Pick a landscape display image from the generated files for the card."""
    d = os.path.join(ASSET_DIR, slug)
    sizes = []
    for f in sorted(os.listdir(d)):
        m = re.match(r"(.+)-(\d+)x(\d+)\.jpg$", f)
        if m:
            sizes.append((m.group(1), f, int(m.group(2)), int(m.group(3))))
    if not sizes:
        die(f"{slug}: no sized images were generated")
    land = next((s for s in sizes if s[2] >= s[3]), sizes[0])
    base, sizefile = land[0], land[1]
    thumb = f"{base}-thumbnail.jpg"
    if not os.path.exists(os.path.join(d, thumb)):
        die(f"{slug}: missing thumbnail {thumb}")
    return base, sizefile, thumb

def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)

def git(*args, capture=False):
    r = subprocess.run(["git", "-C", REPO, *args],
                       capture_output=capture, text=True)
    if r.returncode != 0 and not capture:
        die(f"git {' '.join(args)} failed")
    return r

def api_get(path):
    with urllib.request.urlopen(f"{API}{path}") as r:
        return json.load(r)

def http_code(url):
    req = urllib.request.Request(url, method="GET",
                                 headers={"Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0

def main():
    publish = "--publish" in sys.argv[1:]
    if not os.path.isdir(SOURCE): die(f"source folder not found: {SOURCE}")
    if not os.access(MKWEB, os.X_OK): die(f"missing {MKWEB}")

    found = discover()                       # slug -> (title, path)
    present = set(found)

    # order: keep existing order for still-present series, append new by mtime
    ordered, seen = [], set()
    for slug in existing_order():
        if slug in present and slug not in seen:
            ordered.append(slug); seen.add(slug)
    for slug in sorted(present - seen,
                       key=lambda s: os.path.getmtime(found[s][1])):
        ordered.append(slug); seen.add(slug)

    # regenerate assets + per-gallery yaml
    for slug in ordered:
        title, path = found[slug]
        note(f"== {title}  ({slug}) ==")
        shutil.rmtree(os.path.join(ASSET_DIR, slug), ignore_errors=True)
        run([MKWEB, path, slug, title], stdout=subprocess.DEVNULL)

    # prune galleries whose source folder is gone
    for name in sorted(os.listdir(ASSET_DIR)):
        if name == "coverpage" or name in present:
            continue
        p = os.path.join(ASSET_DIR, name)
        if os.path.isdir(p):
            note(f"removing dropped series: {name}")
            shutil.rmtree(p, ignore_errors=True)
            for leftover in (os.path.join(DATA_DIR, f"{name}.yml"),
                             os.path.join(PAGE_DIR, f"{name}.md")):
                if os.path.exists(leftover): os.remove(leftover)

    # rebuild overview.yml (card preview = first landscape photo)
    lines = [
        "# Generated by tools/sync-galleries.py -- do not edit by hand.",
        "# Order = display order (two cards per row). Change folder names or",
        "# their order at the source and re-run the script.",
    ]
    for slug in ordered:
        title = found[slug][0]
        base, sizefile, thumb = landscape_preview(slug)
        lines += ["-",
                  f"  title: {title}",
                  f"  directory: {slug}",
                  f"  picture_path: {slug}",
                  "  preview:",
                  f"    filename: {base}",
                  "    sizes:",
                  f"    - {sizefile}",
                  f"    thumbnail: {thumb}"]
    open(OVERVIEW, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    # (re)create stub pages -- bracket lookup so hyphenated slugs resolve
    for slug in ordered:
        title = found[slug][0]
        page = (f"---\nlayout: gallery\ntitle: {title}\n"
                f"no_menu_item: true\nsupport: [jquery, gallery]\n---\n"
                f'{{% assign g = site.data.galleries["{slug}"] %}}\n'
                f"{{% include gallery-layout.html gallery=g %}}\n")
        open(os.path.join(PAGE_DIR, f"{slug}.md"), "w", encoding="utf-8").write(page)

    note("\nGalleries now published, in order:")
    for slug in ordered:
        note(f"  - {found[slug][0]}")

    # local build as a correctness gate
    note("\nBuilding locally ...")
    build = subprocess.run(["bundle", "exec", "jekyll", "build"], cwd=REPO,
                           capture_output=True, text=True)
    if build.returncode != 0:
        note(build.stdout[-2000:]); note(build.stderr[-2000:])
        die("local build failed")

    # every referenced local asset must exist in _site
    site = os.path.join(REPO, "_site")
    refs, missing = set(), []
    for root, _, files in os.walk(site):
        for f in files:
            if f.endswith(".html"):
                for m in re.findall(r'src="/JCfoto/([^"]*)"',
                                    open(os.path.join(root, f), encoding="utf-8").read()):
                    refs.add(m)
    for r in sorted(refs):
        if not os.path.exists(os.path.join(site, r)):
            missing.append(r)
    if missing:
        note("\n".join(missing)); die("built site references missing files")
    note("Local build OK, no broken image references.")

    note("\nChanges in the working tree:")
    note(git("status", "--short", capture=True).stdout.rstrip() or "  (none)")

    if not publish:
        note("\nNothing published. Review locally with:")
        note(f"    cd {REPO} && bundle exec jekyll serve")
        note(f"    open {LIVE}/   (use the /JCfoto/ path)")
        note("Then publish with:")
        note("    tools/sync-galleries.py --publish")
        return

    # publish
    if (not git("status", "--porcelain", capture=True).stdout.strip()):
        note("\nNo changes to publish."); return
    git("add", "-A")
    git("commit", "-q", "-m",
        "Sync galleries with photo folders\n\n"
        "Regenerated by tools/sync-galleries.py from the source folders.\n\n"
        "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>")
    note("Pushing ...")
    git("push", "-q", "origin", "main")

    time.sleep(10)
    run_id = api_get("/actions/runs?per_page=1")["workflow_runs"][0]["id"]
    note(f"Watching deploy run {run_id} ...")
    status = ""
    for _ in range(40):
        r = api_get(f"/actions/runs/{run_id}")
        status = f"{r['status']} {r['conclusion']}"
        if r["status"] == "completed": break
        time.sleep(15)
    note(f"deploy: {status}")
    if status != "completed success":
        die("deploy did not succeed -- see https://github.com/bonantine/JCfoto/actions")

    note("Verifying live site ...")
    ts, bad = int(time.time()), False
    for slug in ordered:
        code = http_code(f"{LIVE}/photography/{slug}.html?cb={ts}")
        note(f"  {code}  /photography/{slug}.html")
        if code != 200: bad = True
    if bad:
        die("some pages are not live yet (the CDN cache can lag a few minutes)")
    note(f"Live and verified: {LIVE}/")

if __name__ == "__main__":
    main()
