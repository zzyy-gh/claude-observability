from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    logs = []
    page.on("console", lambda m: logs.append(f"{m.type}: {m.text}"))
    page.goto("http://localhost:8000")
    page.wait_for_load_state("networkidle")
    page.wait_for_selector("#connTxt:has-text('connected')", timeout=10000)
    print("connected:", page.text_content("#connTxt"))

    # send a request that forces a background task + a Bash permission prompt
    page.fill("#input",
        "Spawn a background task that uses Bash to write a file note.txt containing the current date, then summarize.")
    page.click("#send")

    # wait for the approval card, screenshot it, then approve
    page.wait_for_selector(".row.perm .allow", timeout=90000)
    page.wait_for_timeout(400)
    page.screenshot(path="ui_awaiting_approval.png", full_page=True)
    print("permission card shown; approving…")
    page.click(".row.perm .allow")

    # wait for the task to complete
    page.wait_for_selector(".badge.completed", timeout=90000)
    page.wait_for_timeout(800)
    page.screenshot(path="ui_completed.png", full_page=True)
    print("task completed.")
    print("chat msgs:", page.locator(".msg").count(), "| tasks:", page.locator(".task").count())
    errs = [l for l in logs if l.startswith("error")]
    print("console errors:", errs if errs else "none")
    browser.close()
