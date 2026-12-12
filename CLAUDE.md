# CLAUDE.md

## Project

`pagecap.py` is a single-file Python CLI that saves whole web pages as PNG files using Playwright's Chromium. User-facing documentation is in `README.md`.

## Setup

```
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Developed on Windows 10 with Python 3.14 and Playwright 1.66. Use the installed Python (a venv is fine if you prefer one). Playwright is the only dependency; do not add more without a good reason.

## Running and testing

There is no automated test suite. `tests/testsite.py` is a local site with made-up credentials that covers the cases. Start it in one terminal:

```
python tests\testsite.py
```

Then run pagecap against it from another, writing outside the repo:

```
python pagecap.py -s -o %TEMP%\pagecap-test http://127.0.0.1:8765/tall25000
python pagecap.py -s -o %TEMP%\pagecap-test -u tester -p test-pass-123 http://127.0.0.1:8765/private
```

(In PowerShell write `$env:TEMP` for `%TEMP%`.) The paths the site serves are listed at the top of the file. Open the PNG and check that the blue band is at the bottom and the green image is there. Never test with real credentials.

Prompts can be driven by piping answers in. The menu only appears for piped input with `-i` or `-m`.

To test `-r`, use `/slowimg` with `-r -i` and pipe in `y` (or `n`) and then `q`. Its image takes 40 seconds the first time, so restart the test site before each try.

## How it fits together

- `run()` checks switches, URLs and the output folder before it loads Playwright, asks for a password or starts a browser.
- `Session` holds one browser context for the whole run, so a login carries over. `open()` navigates and logs in; `save()` names and writes the file.
- `run_session()` does the first capture or list, then `menu()` asks what to do next. It sets `Session.can_ask`: `-r` only asks about retries when someone can answer, and never for the `-f` list given at startup (batch), but does for lists loaded at the menu.
- `-x` (`Session.already_saved()`) is checked before the page is loaded; `-d` (`Session.pause()`) waits before every capture but the first.
- With `-f`, `Session.report()` and `filter_urls()` collect problems and `run()` writes them with `write_error_log()`.
- `#Switches` lines in a list file are read by `plan_list()`/`list_switches()`, which reuse `build_parser()` (with `QuietParser`) and give each URL an `Options`; `capture_all()` applies them. All switches count except `-m`; `-s` and `-i` only on the last line of the main list. `Session.apply()` also swaps output folder and login (a new context, so the password goes only to the first URL after the line); `Options.output` and `.login` are `None` for "as started". Passwords are masked in messages (`secrets_in()`).
- `check_url()` drops a trailing `/`, also at the end of a query.
- `screenshots()` scrolls first so lazy content loads, then returns one PNG or several chunks. Without `-n` it cuts off at `MAX_HEIGHT`.
- Chromium renders a single screenshot wrongly, without an error, somewhere above 150,000 px (`SAFE_HEIGHT`) and below 342,000 px. Above `SAFE_HEIGHT`, `stitch()` joins slices into one PNG. Pillow is only needed there, and is offered for installation on demand.

## Conventions

- **Switches:** every switch has a `--long` form and a single letter that works in both cases (`-s` and `-S`). Keep `build_parser()` and the table in `README.md` in step.
- **Version:** bump `__version__` when behaviour changes.
- **Playwright is imported late** (`load_playwright()`), so that `-h` works and a missing package can be offered for installation. Do not import it at the top of the file.
- **Output:** never overwrite an existing file; write through `write_png()`.
- **Messages:** saved file names go to stdout; warnings and errors go through `warn()` to stderr. Ask questions with `ask()`, which returns `None` on Ctrl+C or end of input.
- **Errors:** catch specific exceptions. One bad page must not stop a list (`Session.run()`); `FatalError` and `LoginError` do.
- **Install commands** shown to the user must be safe to paste into PowerShell (quote arguments containing `>`).

## Security rules

- Never write a password or session to disk, and mask the password in messages (`Session.report()`).
- The password is only offered to the site of the first URL. Keep the host check in `form_login()` and the `origin` on HTTP credentials.
- A failed login ends the run, so a wrong password is not retried until the account is locked.
- Once logged in, do not submit a password form on the page that was asked for: it may be a "change password" form.
- Do not add tricks to get past bot detection or CAPTCHAs. `-m` lets the user log in by hand.

## Ideas not done

- Expanding panels that scroll inside a page.
- Dismissing cookie banners.
- Two-step login forms with `-u`.
- Optional outputs, each an extra file next to the PNG, with any new library offered for installation on demand like Pillow (no new required dependency):
  - `--pdf`: `page.pdf()` from Playwright (Chromium, headless). Real text and clickable links; use `emulate_media(media="screen")` and `print_background`. Links cannot be switched off in Chromium, so for "no links" remove the `href` attributes by script before printing or strip the link annotations afterwards (`pypdf`/`pikepdf`). Chromium limits the page size to about 200 in, so pages taller than that need several PDF pages.
  - `--text`: the page's text from the DOM (`inner_text()`), saved as a `.txt` file. No OCR needed.
  - `--ocr`: for pages with text inside images that `--text` misses. It implies `--text`: first the DOM text, then OCR of the images only, not of the whole screenshot (that would repeat the DOM text, and very tall pictures are too big for OCR engines). Take the `<img>` elements (and perhaps CSS backgrounds), skip tiny or decorative ones, OCR each and put the result at its place in the text, marked as image text. Candidates: RapidOCR (pip only), pytesseract (needs the Tesseract program).
