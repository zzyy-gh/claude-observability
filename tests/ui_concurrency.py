from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1320, "height": 860})
    errs = []
    page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    page.goto("http://localhost:8000")
    page.wait_for_load_state("networkidle")
    page.wait_for_selector("#connTxt:has-text('connected')", timeout=10000)

    page.click("#modeToggle button[data-mode='auto']")  # auto-approve for a smooth demo
    page.fill("#input",
        "Start THREE separate background tasks at once, each in its own worker: "
        "(1) write fib.py that prints the first 10 Fibonacci numbers and run it; "
        "(2) write a haiku about concurrency to haiku.txt; "
        "(3) create colors.json listing five colors with hex codes. "
        "Spawn all three right now, then tell me they're running.")
    page.click("#send")

    # wait until 3 task cards exist (workers running in parallel)
    page.wait_for_function("document.querySelectorAll('.task').length >= 3", timeout=90000)
    # prove responsiveness: chat again WHILE tasks run
    page.fill("#input", "While those run — how many tasks are going right now?")
    page.click("#send")
    page.wait_for_timeout(1500)
    page.screenshot(path="ui_concurrent_running.png", full_page=True)
    running = page.locator(".badge.running").count()
    print("task cards:", page.locator(".task").count(), "| running badges at snapshot:", running)

    # let them all finish
    page.wait_for_function(
        "document.querySelectorAll('.badge.completed,.badge.failed').length >= 3", timeout=180000)
    page.wait_for_timeout(1000)
    page.screenshot(path="ui_concurrent_done.png", full_page=True)
    print("completed badges:", page.locator(".badge.completed").count(),
          "| failed:", page.locator(".badge.failed").count())
    print("console errors:", errs if errs else "none")
    browser.close()
