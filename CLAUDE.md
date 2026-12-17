# CLAUDE.md

## Project

`pagecap.py` is a single-file Python CLI that saves whole web pages as JPG (or PNG) files using Playwright's Chromium. User-facing documentation is in `README.md`.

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

(In PowerShell write `$env:TEMP` for `%TEMP%`.) `/rich` is for `-t -c -e` (it needs Pillow). The paths the site serves are listed at the top of the file. Open the picture and check that the blue band is at the bottom and the green image is there. Never test with real credentials.

Prompts can be driven by piping answers in. The menu only appears for piped input with `-i` or `-m`.

To test `-r`, use `/slowimg` with `-r -i` and pipe in `y` (or `n`) and then `q`. Its image takes 40 seconds the first time, so restart the test site before each try.

## How it fits together

- `run()` checks switches, URLs and the output folder before it loads Playwright, asks for a password or starts a browser.
- `Session` holds one browser context for the whole run, so a login carries over. `open()` navigates and logs in; `save()` names and writes the file.
- `run_session()` does the first capture or list, then `menu()` asks what to do next. It sets `Session.can_ask`: `-r` only asks about retries when someone can answer, and never for the `-f` list given at startup (batch), but does for lists loaded at the menu.
- `-x` (`Session.missing_kinds()`) is checked before the page is loaded. It returns `(picture, pdf, text)` for what is still missing, or `None` if all the files asked for exist; `save()` and `save_extras()` take that as `kinds`, so existing JPG/PDF/text files are not redone but missing ones are; `-d` (`Session.pause()`) waits before every capture but the first.
- With `-f`, `Session.report()` and `filter_urls()` collect problems and `run()` writes them with `write_error_log()`.
- `#Switches` lines in a list file are read by `plan_list()`/`list_switches()`, which reuse `build_parser()` (with `QuietParser`) and give each URL an `Options`; `capture_all()` applies them. All switches count except `-m`; `-s` and `-i` only on the last line of the main list. `Session.apply()` also swaps output folder and login (a new context, so the password goes only to the first URL after the line); `Options.output` and `.login` are `None` for "as started". Passwords are masked in messages (`secrets_in()`).
- `-t`, `-c` and `-e` write `.txt`/`.pdf` files from `Session.save_extras()`, after the picture is saved, so a failure there leaves it. They replace the picture unless `-g` is given (`Session.format` is `"jpg"`, `"png"` or `None`; `screenshots(fmt=None)` only loads the page); `-x` checks the files that would be written. `-c` implies `-t` (`options_from()`): `page_text()` marks the images in the DOM, reads each with `locator.screenshot()` and RapidOCR (`ocr_engine()`, offered for installation on demand) and puts the text in place of the marker. `page_pdf()` uses `page.pdf()` (headless only, so with `-m` `manual_pdf()` reloads the page in a hidden browser with the window's cookies; the first PDF per site is compared with the window's text (`word_overlap()`), and a site that differs is skipped and written to `NOPDF_FILE` in the home folder, so a bot check cannot give a PDF of the wrong page. `PAGECAP_NOPDF_FILE` overrides the file for tests; `/botcheck` on the test site imitates a bot check), screen media, and `NO_LINKS_JS` for `-l`; Chromium caps a PDF page at about 200 in, hence `MAX_PDF_PAGE`.
- `-k NAME` (kept logins; `-z NAME` deletes one and exits): `Session.kept` is read at start (`read_login()`) and passed as `storage_state` to the context made for the run's own login only (`at_start_login()`; not for a `#Switches` login; `-k`/`-z` are ignored on such a line). `Session.run()` copies the state after every capture (`snapshot_login()`), so a window closed by hand loses nothing; `keep_login()` writes it at the end, filtered to `seen_hosts` (hosts of top-level navigations, plus those already in the loaded login) and does nothing if no cookies are left. NAME is checked by `login_name()` (it becomes the file name). Test with `PAGECAP_LOGIN_DIR` set to a temp folder: `-u tester -p test-pass-123 -k demo` on `/private`, then `-k demo` alone gives the same picture; without `-k` it gives the login form. (Real `%APPDATA%` is not used; the files live under the user profile.)
- `-m` needs no URL (without `-f`): the window opens on an empty tab for the user to type in; `Session.has_page()` keeps that tab (or an error page) from being captured.
- `-b` (implies `-m`) makes `Session.capture()` call `browse_site()` for the first URL of each site not in `Session.sites` (`related_hosts()`): the page opens in the window, the user presses Enter/s/q, then the window's page is saved and the requested URL after it if it differs (`same_page()`). `Session.skipped` hosts are passed over, `Session.quit` ends the list and the menu. Sites seen at the first prompt or with `p` count as done.
- List files are not one URL per line: `urls_in_line()` (used by `plan_list()`) returns the words starting with `http:`, `https:` or `file://`, trimmed by `trim_link()`; other text is ignored silently. Scheme-less lines are therefore skipped. URLs given on the command line, on a `#Switches` line or at a prompt still go through `check_url()` as they are. Malformed ones are reported by `filter_urls()`.
- `---` blocks: `read_url_file()` drops everything from a line starting with `---` through the next such line (`without_blocks()`), before anything else sees the lines; unclosed means to the end of the file, with a note.
- Exclusion lines (`Skips`): `-URL` at the start of a line skips that exact URL (`url_key()`) from there on; `--URL` anywhere in a line skips its domain (leading `www.` dropped) and subdomains in the whole list, so it is applied after the outermost `plan_list()` has read everything, included lists too. Only an address written against the dashes is a rule, and nothing else on the line is captured. `- URL` with a space is a bullet. Command-line URLs are not filtered.
- `check_url()` drops a trailing `/`, also at the end of a query.
- `screenshots()` scrolls first so lazy content loads, then returns one picture or several chunks. Without `-n` it cuts off at `MAX_HEIGHT`.
- The picture is a JPG (`JPG_QUALITY`) unless `-g p` asks for a PNG; `-g` takes `j` or `p` (`ImageFormat`). A bare `-g`, `-o`, `-w` or `-d` (`NEEDS_VALUE`), on the command line or a `#Switches` line, makes `ask_values()` ask before parsing (outside the stdout redirect in `list_switches()`); no answer raises `FatalError`. None of them has a silent default. `-n` alone stays valid and means one picture (`add_default_chunk()`). A JPEG cannot be taller than 65,535 px, so for JPG `screenshots()` splits anything taller than `MAX_JPG_HEIGHT` into parts, also with `-n` alone. Chromium renders a single PNG screenshot wrongly, without an error, somewhere above 150,000 px (`SAFE_HEIGHT`) and below 342,000 px; above `SAFE_HEIGHT`, `stitch()` joins slices into one PNG. Pillow is only needed there, and is offered for installation on demand.

## linkcap

`linkcap.py` is a separate stdlib-only script (own `__version__`). It polls the clipboard (Windows API through ctypes, tkinter elsewhere) and appends links through `LinkFile`, which keeps links it could not write and retries. `-o` removes the file before capture. Test it by setting the clipboard from PowerShell (`Set-Clipboard`) while it runs in the background, and put the user's clipboard back afterwards.

## Conventions

- **Switches:** every switch has a `--long` form and a single letter that works in both cases (`-s` and `-S`). Keep `build_parser()` and the table in `README.md` in step.
- **Version:** bump `__version__` when behaviour changes.
- **Playwright is imported late** (`load_playwright()`), so that `-h` works and a missing package can be offered for installation. Do not import it at the top of the file.
- **Output:** never overwrite an existing file; write through `write_image()`.
- **Messages:** saved file names go to stdout; warnings and errors go through `warn()` to stderr. Ask questions with `ask()`, which returns `None` on Ctrl+C or end of input.
- **Errors:** catch specific exceptions. One bad page must not stop a list (`Session.run()`); `FatalError` and `LoginError` do.
- **Install commands** shown to the user must be safe to paste into PowerShell (quote arguments containing `>`).

## Security rules

- Never write a password to disk, and mask it in messages (`Session.report()`). A session (cookies) is written only by `-k`, which the user must ask for: encrypted with Windows DPAPI (`dpapi()`), only for the sites the window went to (`state_for_hosts()`), in `LOGIN_DIR` in the user profile, never in the output folder or the repo. Without DPAPI (not Windows) the file is plain text (mode 600) and only after the user answers 1 to the question in `run()`; no answer aborts. `PAGECAP_PLAIN_LOGINS=1` exercises that path on Windows (testing only). Never log or print cookie values.
- The password is only offered to the site of the first URL. Keep the host check in `form_login()` and the `origin` on HTTP credentials.
- A failed login ends the run, so a wrong password is not retried until the account is locked.
- Once logged in, do not submit a password form on the page that was asked for: it may be a "change password" form.
- Do not add tricks to get past bot detection or CAPTCHAs. `-m` lets the user log in by hand.

## Where we stopped

Nothing pending. Kept logins (`-k NAME`, `-z NAME`, v3.7.0) were tested by the user by hand on Windows and on a Mac (the 1/2/3 plain-text question included) and work as described. `-k` and `-z` on a `#Switches` line stay ignored with a note, by the user's decision; honoring `-k` on the first `#Switches` line before any URL was offered and declined for now.

## Ideas not done

- Expanding panels that scroll inside a page.
- Dismissing cookie banners.
- Two-step login forms with `-u`.
- Encrypting kept logins on systems other than Windows (today they are plain text there, after a question). Not tested on a real non-Windows system.
