# pagecap

Save a whole web page, including the parts you would have to scroll to, as one PNG.

## Install

Needs Python 3.9 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
```

If Playwright or its Chromium browser is missing when you run pagecap, it offers to install it.

## Use

```powershell
.venv\Scripts\python pagecap.py https://en.wikipedia.org/wiki/Screenshot
```

This writes `en.wikipedia.org-wiki-Screenshot.png` to the current directory. Existing files are never overwritten: the next capture becomes `...-2.png`, then `...-3.png`.

| Switch | Meaning |
|---|---|
| `-m`, `--manual` | Open a browser window and log in yourself |
| `-f`, `--file` | Text file with one URL per line |
| `-o`, `--output` | Folder for the PNG files, created if needed (default: current folder) |
| `-n`, `--nolimit` `[PX]` | Capture pages taller than 30,000 px, as one PNG or in chunks |
| `-s`, `--silent` | Exit after the capture or the list, without asking what next |
| `-i`, `--interactive` | Ask what to do next even if input is not a terminal |
| `-u`, `--username` | Username, for pages behind a login |
| `-p`, `--password` | Password. Leave it out to be asked for it |
| `-v`, `--version` | Show the version |
| `-h`, `--help` | Show the help |

Every single-letter switch works in upper case too (`-M` is the same as `-m`). Long switches are written in lower case. `https://` is assumed if the URL has no scheme. Put quotes around URLs that contain `&`.

### Several pages with one login

All pages of a run share one browser, so you log in once.

```powershell
.venv\Scripts\python pagecap.py -u NAME https://site/first https://site/second
```

```powershell
.venv\Scripts\python pagecap.py -u NAME -f urls.txt
```

In `urls.txt`, empty lines and lines starting with `#` are skipped. A page that fails does not stop the others, but a failed login does, so that a wrong password is not tried again and again.

The password is only offered to the site of the first URL (and its parent or sub domains). Pages elsewhere are captured as a visitor sees them.

The password and login are held in memory while pagecap runs. Nothing is saved for the next run.

### Manual login

```powershell
.venv\Scripts\python pagecap.py -m https://site/page
```

A browser window opens. Log in there, then press Enter in PowerShell. With one URL, that captures the page shown in the newest tab, named after its address. With several URLs or `-f`, it captures the whole list.

Use `-m` for two-step logins, single sign-on and one-time codes.

### What to do next

After capturing, pagecap asks (unless `-s` is given):

- **q** quits.
- **l** loads a list file.
- **u** asks for a URL and captures it.
- **p** captures the page shown in the browser window (only with `-m`).

The login carries over. When input is not a terminal (in a script that pipes input, say), pagecap exits instead of asking, unless `-i` or `-m` is given. Use `-s` in scripts and scheduled tasks, where nobody is there to answer:

```powershell
.venv\Scripts\python pagecap.py -s -f urls.txt
```

With `-m -s` you still press Enter once, after logging in. `-s` does not hide messages, and a password or install question is still asked if one is needed.

### Very tall pages

Pages are cut off at 30,000 px unless `-n` is given.

```powershell
.venv\Scripts\python pagecap.py -n https://site/page
```

```powershell
.venv\Scripts\python pagecap.py -n 20000 https://site/page
```

- **`-n` alone** saves the whole page as one PNG. Many viewers have trouble opening very tall pictures, and pagecap warns about it. Above 150,000 px the picture has to be joined from slices, which needs Pillow; pagecap offers to install it.
- **`-n PX`** saves the whole page as `name-part01.png`, `name-part02.png`, and so on, each at most PX px high (at least 100). A page that fits in one chunk keeps its normal name.

Even with `-n`, pagecap stops at 1,000,000 px, because some pages keep growing for as long as you scroll.

### File names

The name is the URL without `https://` or `http://`, with `/` turned into `-`. Characters that Windows does not allow (`: ? * " < > | \`) also become `-`. Very long names are shortened and given a short hash. Names Windows reserves, such as `con`, get a `_` in front.

### Logins

With `-u`, two kinds are handled:

- **HTTP authentication** (the browser's own password box). The password is only sent to the exact scheme, host and port in the first URL, so give the address the site really uses (for example with `www.`).
- **A login form** with username and password on the same page. pagecap fills it in, then goes back to your URL. The form has to be shown when you open that URL, or be redirected to on the same host or a parent or sub domain of it.

Not handled by `-u`: two-step forms (username first, password on the next page), single sign-on on another domain, one-time codes and CAPTCHAs. Try `-m` for these.

A password given with `-p` can be seen in your shell history and the process list. Using `-u` alone and typing it at the prompt avoids that.

## When something is wrong

- A URL that cannot be used is reported and skipped; the other pages are still captured.
- A page that cannot be loaded (unknown host, refused connection, file download, and so on) is reported with its URL.
- The output folder is checked before you are asked for a password.
- Ctrl+C stops the run.

The exit code is 0 when everything was captured, 1 when something failed, 2 for a mistake in the switches, and 130 after Ctrl+C.

## Limits

- Pages are rendered 1280 pixels wide, and cut off at 30,000 pixels high unless `-n` is given.
- Cookie banners and popups appear in the picture.
- Panels that scroll inside the page are not expanded, only the page itself.
- Some sites block automated browsers, also with `-m`.
- The PNG is a picture: its text cannot be selected or searched.
