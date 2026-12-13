import json, sys, time
from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
RESULTS = BASE + "/journeys?from=106&to=216&departure=2026-11-11T08:00"
SIZES = [(320, 640), (375, 812), (768, 1024), (1024, 768), (1440, 900)]
report = {"checks": [], "console_errors": [], "failed_requests": [], "screens": []}

def check(name, ok, detail=""):
    report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f" -> {detail}" if detail and not ok else ""))

def hook(page, tag):
    page.on("console", lambda m: report["console_errors"].append(f"[{tag}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: report["console_errors"].append(f"[{tag}] pageerror {e}"))
    page.on("requestfailed", lambda r: report["failed_requests"].append(f"[{tag}] {r.method} {r.url} {r.failure}"))
    page.on("response", lambda r: report["failed_requests"].append(f"[{tag}] HTTP {r.status} {r.url}") if r.status >= 500 else None)


def snap_map(page):
    """QA-only: paint the WebGL canvas contents (read back from the canvas) as an <img> over it so screenshots include the map."""
    page.evaluate("""() => { document.querySelectorAll('img.qa-snap').forEach(e => e.remove()); const c = document.querySelector('.map__canvas canvas'); if (!c) return;
      const img = document.createElement('img'); img.className = 'qa-snap'; img.src = c.toDataURL('image/png');
      img.style.cssText = 'position:absolute;left:0;top:0;width:' + c.clientWidth + 'px;height:' + c.clientHeight + 'px;pointer-events:none;z-index:2'; c.parentElement.appendChild(img); }""")

def overflow(page):
    return page.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    webgl = None
    for (w, h) in SIZES:
        ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
        page = ctx.new_page(); hook(page, f"{w}")
        # QA-only: keep the WebGL buffer so screenshots and pixel checks can see the map (app code is unchanged)
        page.add_init_script("""const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function(t, o) { if (t && String(t).startsWith('webgl')) o = Object.assign({}, o, {preserveDrawingBuffer: true}); return g.call(this, t, o); };""")
        tag = f"{w}px"
        # 1. initial state
        page.goto(BASE + "/", wait_until="networkidle")
        page.screenshot(path=f"shots/{w}-01-home.png", full_page=False)
        o = overflow(page); check(f"{tag} home has no horizontal overflow", o["sw"] <= o["iw"], o)
        check(f"{tag} home states direct+one-transfer scope", page.get_by_text("Direct buses and one transfer").count() == 1)
        # 2. results
        page.goto(RESULTS, wait_until="networkidle")
        page.wait_for_selector("article.journey-card", timeout=20000)
        n = page.locator("article.journey-card").count()
        check(f"{tag} results rendered journeys", n >= 20, n)
        page.screenshot(path=f"shots/{w}-02-results.png", full_page=False)
        page.screenshot(path=f"shots/{w}-02-results-full.png", full_page=True)
        o = overflow(page); check(f"{tag} results no horizontal overflow", o["sw"] <= o["iw"], o)
        check(f"{tag} transfer chain with walk is shown", page.get_by_text("Walk about").count() > 0)
        check(f"{tag} fastest label shown once", page.locator("article.journey-card >> text=Fastest").count() == 1)
        # 3. detail (transfer journey with walk)
        card = page.locator("article.journey-card", has=page.get_by_text("Walk about")).first
        card.get_by_role("link", name="View journey").click()
        page.wait_for_selector("ol.itinerary", timeout=20000)
        if w < 768:
            page.get_by_role("group", name="Show itinerary or map").get_by_role("button", name="Itinerary").screenshot(path=f"shots/{w}-03a-switch.png")
            page.screenshot(path=f"shots/{w}-03b-detail-list.png", full_page=False)
            page.get_by_role("group", name="Show itinerary or map").get_by_role("button", name="Map").click()
        page.wait_for_selector(".map__canvas canvas", timeout=20000)
        time.sleep(1.5)
        px = page.evaluate("""() => { const c = document.querySelector('.map__canvas canvas'); const t = document.createElement('canvas'); t.width = c.width; t.height = c.height; const x = t.getContext('2d'); x.drawImage(c, 0, 0); const d = x.getImageData(0,0,t.width,t.height).data; let blue=0, orange=0, magenta=0; for (let i=0;i<d.length;i+=4){ const r=d[i],g=d[i+1],b=d[i+2]; if(r==31&&g==78&&b==140) blue++; else if(r==194&&g==65&&b==12) orange++; else if(r==162&&g==28&&b==175) magenta++; } return {blue, orange, magenta}; }""")
        check(f"{tag} map PIXELS show leg 1 (blue), leg 2 (orange) and the transfer marker", px["blue"] > 50 and px["orange"] > 50 and px["magenta"] > 10, px)
        snap_map(page)
        page.screenshot(path=f"shots/{w}-03-detail.png", full_page=False)
        snap_map(page)
        page.screenshot(path=f"shots/{w}-03-detail-full.png", full_page=True)
        o = overflow(page); check(f"{tag} detail no horizontal overflow", o["sw"] <= o["iw"], o)
        canvas = page.locator(".map__canvas canvas").first
        bb = canvas.bounding_box()
        check(f"{tag} map canvas has size", bb and bb["width"] > 200 and bb["height"] > 150, bb)
        fit = page.evaluate("() => { const c = document.querySelector('.map__canvas canvas'); const f = document.querySelector('.map__frame').getBoundingClientRect(); return {canvasH: c.clientHeight, frameH: f.height, canvasW: c.clientWidth, frameW: f.width}; }")
        check(f"{tag} map canvas fills its frame (no collapsed 300px canvas)", abs(fit["canvasH"] - fit["frameH"]) <= 4 and abs(fit["canvasW"] - fit["frameW"]) <= 4, fit)
        legs = page.locator(".leg--bus").count()
        check(f"{tag} two bus legs + a walk block", legs == 2 and page.locator(".leg--walk").count() == 1, legs)
        if w < 768:
            snap_map(page)
            page.screenshot(path=f"shots/{w}-03c-detail-map.png", full_page=False)
            page.get_by_role("group", name="Show itinerary or map").get_by_role("button", name="Itinerary").click()
        # leg selection -> map highlight (aria-pressed + legend), screenshot
        page.locator(".leg__head").nth(1).click()
        if w < 768:
            check(f"{tag} selecting a leg on a phone jumps to the map view", page.locator(".map-layout--planned").get_attribute("data-view") == "map")
            time.sleep(1.0)
            page.get_by_role("group", name="Show itinerary or map").get_by_role("button", name="Itinerary").click()
        time.sleep(1.0)
        check(f"{tag} selecting leg 2 marks it pressed", page.locator(".leg__head").nth(1).get_attribute("aria-pressed") == "true")
        snap_map(page)
        page.screenshot(path=f"shots/{w}-04-leg-selected.png", full_page=False)
        webgl = webgl or page.evaluate("() => !!document.createElement('canvas').getContext('webgl2') || !!document.createElement('canvas').getContext('webgl')")
        ctx.close()
    check("WebGL available in this headless browser", webgl)

    # Desktop-only deeper flows
    ctx = b.new_context(viewport={"width": 1440, "height": 900}); page = ctx.new_page(); hook(page, "flows")
    # autocomplete via typing + keyboard
    page.goto(BASE + "/", wait_until="networkidle")
    page.get_by_role("combobox", name="From").fill("roop")
    page.wait_for_selector("[role=listbox] [role=option]")
    page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
    page.get_by_role("combobox", name="To").fill("alpana")
    page.wait_for_selector("[role=listbox] [role=option]")
    page.keyboard.press("ArrowDown"); page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
    check("autocomplete: keyboard selects real stops", page.get_by_text("Selected stop").count() >= 1)
    page.screenshot(path="shots/1440-05-autocomplete.png")
    page.get_by_label("Depart after: date").fill("2026-11-11"); page.get_by_label("Depart after: time").fill("08:00")
    page.get_by_role("button", name="Search journeys").click()
    page.wait_for_selector("article.journey-card", timeout=20000)
    check("search via form lands on /journeys with URL state", "from=" in page.url and "to=" in page.url, page.url)
    # swap + same stop validation
    page.goto(BASE + "/", wait_until="networkidle")
    page.get_by_role("combobox", name="From").fill("roop"); page.wait_for_selector("[role=option]"); page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
    page.get_by_role("combobox", name="To").fill("roop"); page.wait_for_selector("[role=option]"); page.keyboard.press("ArrowDown"); page.keyboard.press("Enter")
    page.get_by_role("button", name="Search journeys").click()
    check("same origin/destination is rejected with a message", page.get_by_text("Origin and destination must be different stops.").count() >= 1)
    page.screenshot(path="shots/1440-06-same-stop.png")
    # empty state
    page.goto(BASE + "/journeys?from=271&to=1046&departure=2026-11-11T08:00", wait_until="networkidle")
    page.wait_for_selector("text=No journey found", timeout=20000)
    check("empty state shows backend message", page.get_by_text("there is no direct bus or one-transfer connection").count() == 1)
    page.screenshot(path="shots/1440-07-empty.png")
    # no service
    page.goto(BASE + "/journeys?from=106&to=216&departure=2041-03-01T08:00", wait_until="networkidle")
    page.wait_for_selector("text=No bus service on this date", timeout=20000)
    page.screenshot(path="shots/1440-08-no-service.png")
    # invalid stop id in link
    page.goto(BASE + "/journeys?from=999999&to=216&departure=2026-11-11T08:00", wait_until="networkidle")
    page.wait_for_selector("text=One of these stops was not found", timeout=20000)
    page.screenshot(path="shots/1440-09-invalid-stop.png")
    # API failure: abort the planner request
    page.route("**/journeys/plan?**", lambda r: r.abort())
    page.goto(RESULTS, wait_until="domcontentloaded")
    page.wait_for_selector("text=Journey search failed", timeout=30000)
    page.screenshot(path="shots/1440-10-api-failure.png")
    check("API failure shows an error with Retry, not an empty result", page.get_by_role("button", name="Retry").count() == 1 and page.get_by_text("No journey found").count() == 0)
    page.unroute("**/journeys/plan?**")
    page.get_by_role("button", name="Retry").click()
    page.wait_for_selector("article.journey-card", timeout=30000)
    check("Retry recovers", page.locator("article.journey-card").count() > 0)
    # slow network
    def slow(route):
        time.sleep(2.5); route.continue_()
    page.route("**/journeys/plan?**", slow)
    t0 = time.time(); page.goto(RESULTS, wait_until="domcontentloaded")
    page.wait_for_selector("[aria-label='Searching journeys']", timeout=10000)
    page.screenshot(path="shots/1440-11-loading.png")
    page.wait_for_selector("article.journey-card", timeout=30000)
    check("slow network: loading state shown, then results", True)
    page.unroute("**/journeys/plan?**")
    # invalid / forged journey id
    page.goto(BASE + "/journeys/j1.bm9wZQ", wait_until="networkidle")
    page.wait_for_selector("text=Journey not found", timeout=20000)
    page.screenshot(path="shots/1440-12-bad-journey.png")
    # direct journey detail
    page.goto(RESULTS, wait_until="networkidle"); page.wait_for_selector("article.journey-card")
    page.locator("article.journey-card", has=page.get_by_text("Direct", exact=True)).first.get_by_role("link", name="View journey").click()
    page.wait_for_selector("ol.itinerary"); page.wait_for_selector(".map__canvas canvas"); time.sleep(1.5)
    check("direct detail has exactly one bus leg and no transfer block", page.locator(".leg--bus").count() == 1 and page.locator(".leg--transfer").count() == 0)
    snap_map(page); page.screenshot(path="shots/1440-13-direct-detail.png")
    # hover a timeline stop -> highlighted row is present after clicking intermediate summary
    page.locator("details.timeline__middle summary").first.click()
    page.locator(".tl-stop--mid a").first.hover()
    check("timeline stop hover highlights a row", page.locator(".tl-stop--active").count() == 1)
    # sorting
    page.go_back(); page.wait_for_selector("article.journey-card")
    page.get_by_label("Sort by").select_option("transfers")
    first = page.locator("article.journey-card").first.inner_text()
    check("sort by fewest transfers puts a direct journey first", "Direct" in first, first[:80])
    # compare
    boxes = page.get_by_role("checkbox", name="Compare")
    for i in range(3): boxes.nth(i).check()
    page.get_by_role("button", name="Compare (3)").click()
    page.wait_for_selector("table.compare"); page.screenshot(path="shots/1440-14-compare.png")
    check("compare table opens", page.locator("table.compare").count() == 1)
    ctx.close()

    # Large result set + a11y quick scan: every image/button has a name, headings order
    ctx = b.new_context(viewport={"width": 1024, "height": 768}); page = ctx.new_page(); hook(page, "a11y")
    page.goto(BASE + "/journeys?from=115&to=7587&departure=2026-11-11T08:00", wait_until="networkidle")
    page.wait_for_selector("article.journey-card", timeout=30000)
    cnt = page.locator("article.journey-card").count()
    check("large result set (busiest stops) renders", cnt >= 10, cnt)
    unnamed = page.evaluate("() => [...document.querySelectorAll('button,a,input,select')].filter(e => !(e.getAttribute('aria-label') || e.textContent.trim() || (e.labels && e.labels.length) || e.getAttribute('title'))).length")
    check("no unnamed interactive controls on results", unnamed == 0, unnamed)
    page.screenshot(path="shots/1024-15-large-results.png")
    ctx.close()
    b.close()

report["summary"] = {"passed": sum(c["ok"] for c in report["checks"]), "failed": sum(not c["ok"] for c in report["checks"]), "console_errors": len(report["console_errors"]), "failed_requests": len(report["failed_requests"])}
json.dump(report, open("qa-report.json", "w"), indent=1)
print(json.dumps(report["summary"]))
for e in report["console_errors"][:15]: print("CONSOLE", e)
for e in report["failed_requests"][:15]: print("NET", e)
