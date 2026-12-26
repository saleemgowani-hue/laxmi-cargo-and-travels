"""Voice to LR - Streamlit app ko jagaaye rakhta hai.
GitHub Actions har 4 ghante chalata hai (.github/workflows/keep_awake.yml).
App so gayi ho to "Yes, get this app back up!" button daba kar jagaata hai.
App ka link badle to sirf neeche wali APP_URL line badlein."""
import re, sys
from playwright.sync_api import sync_playwright

APP_URL = "https://laxmi-cargo-and-travels.streamlit.app/"
WAKE = re.compile(r"get this app back up", re.I)


def app_text(page):
    """App ke andar ka text (Streamlit Cloud app ko iframe mein dikhata hai)."""
    for fr in page.frames:
        try:
            box = fr.locator('[data-testid="stAppViewContainer"]')
            if box.count():
                t = " ".join(box.first.inner_text(timeout=3000).split())
                if t:
                    return t
        except Exception:
            pass
    return ""


def main():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        print("Khol rahe hain:", APP_URL)
        page.goto(APP_URL, wait_until="domcontentloaded", timeout=90_000)
        clicked = False
        for _ in range(60):                 # 5 minute tak: jagne mein samay lagta hai
            page.wait_for_timeout(5000)
            if "share.streamlit.io" in page.url:
                print("::warning::App nahi khuli - link galat hai ya app private hai. Streamlit > app > Settings > Sharing mein Public karein.")
                b.close()
                return True
            btn = page.get_by_role("button", name=WAKE)
            if btn.count():
                if not clicked:
                    print("App so rahi thi - jaga rahe hain...")
                    btn.first.click()
                    clicked = True
                continue
            t = app_text(page)
            if t:
                print("App jaag rahi hai:", t[:80])
                page.wait_for_timeout(15_000)   # thodi der khuli rakho
                b.close()
                return True
        print("5 minute mein app nahi khuli.")
        b.close()
        return False


if __name__ == "__main__":
    try:
        ok = main()
    except Exception as e:
        print("Error:", e)
        ok = False
    sys.exit(0 if ok else 1)
