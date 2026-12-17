# pagecap

Save a whole web page, including the parts you would have to scroll to, as one picture: a JPG by default (quality 90, small files), or a PNG with `-g p` (lossless, so fine text and sharp edges stay crisp, but larger files).

## Install

Needs Python 3.9 or newer.

```powershell
python -m pip install -r requirements.txt
python -m playwright install chromium
```

If Playwright or its Chromium browser is missing when you run pagecap, it offers to install it.

## Use

```powershell
python pagecap.py https://en.wikipedia.org/wiki/Screenshot
```

This writes `en.wikipedia.org-wiki-Screenshot.jpg` to the current directory. Existing files are never overwritten: the next capture becomes `...-2.jpg`, then `...-3.jpg`.

| Switch | Meaning |
|---|---|
| `-m`, `--manual` | Open a browser window and log in yourself |
| `-b`, `--browse` | Like `-m`, and stop at the first page of each new site, so that you can get past a disclaimer or a login in the window |
| `-f`, `--file` | Text file with URLs in it (see [list files](#list-files)) |
| `-o`, `--output` | Folder for the picture files, created if needed (default: current folder) |
| `-n`, `--nolimit` `[PX]` | Capture pages taller than 30,000 px, as one picture or in chunks |
| `-w`, `--width` `PX` | Width of the browser window in pixels, 100 to 10000 (default: 1200) |
| `-g`, `--image` `j`\|`p` | The picture format: `j` for JPG (the default) or `p` for PNG. With `-t`, `-c` or `-e`, no picture is saved unless `-g` is given. Asked for if left out |
| `-t`, `--text` | Also save the text of the page as a `.txt` file |
| `-c`, `--ocr` | Like `--text`, and also read the text inside the images |
| `-e`, `--pdf` | Also save a PDF of the page, with its text and links |
| `-l`, `--nolinks` | Leave the links out of the PDF |
| `-d`, `--delay` `X` | Wait X seconds between captures (default: 0) |
| `-x`, `--exclude` | Skip files that already exist in the output folder (a page is skipped when all the files asked for exist; missing ones are still made) |
| `-r`, `--retry` | If some images did not load, ask whether to load the page again |
| `-s`, `--silent` | Exit after the capture or the list, without asking what next |
| `-i`, `--interactive` | Ask what to do next even if input is not a terminal |
| `-u`, `--username` | Username, for pages behind a login |
| `-p`, `--password` | Password. Leave it out to be asked for it |
| `-k`, `--keep-login` NAME | Use the [login kept](#kept-logins--k) under NAME, and keep this run's login under it (encrypted on Windows; elsewhere plain text, after a question) |
| `-z`, `--forget-login` NAME | Delete the login kept under NAME, and exit |
| `-v`, `--version` | Show the version |
| `-h`, `--help` | Show the help |

Every single-letter switch works in upper case too (`-M` is the same as `-m`). Long switches are written in lower case. `https://` is assumed if a URL given on the command line or at a prompt has no scheme. A trailing `/` is ignored (`site/page/` is the same as `site/page`). Put quotes around URLs that contain `&`.

### Several pages with one login

All pages of a run share one browser, so you log in once.

```powershell
python pagecap.py -u NAME https://site/first https://site/second
```

```powershell
python pagecap.py -u NAME -f urls.txt
```

In `urls.txt`, empty lines and lines starting with `#` are skipped (except [`#Switches`](#switches-inside-a-list-file) lines). A page that fails does not stop the others, but a failed login does, so that a wrong password is not tried again and again.

The password is only offered to the site of the first URL (and its parent or sub domains). Pages elsewhere are captured as a visitor sees them.

### Commenting out part of a list

A line that starts with `---` opens a block, and the next line that starts with `---` closes it. Both lines and everything between them are ignored, including URLs, `#Switches` lines and `-`/`--` rules.

```
https://site/captured
--- not today
https://site/ignored
---
https://site/captured-too
```

If a block is never closed, the rest of the file is ignored and pagecap says so.

### Leaving pages out of a list

A dash written directly against a URL turns it into a rule:

| Line in the list | Effect |
|---|---|
| `-http://www.dr.dk` | Not captured, and `http://www.dr.dk` is skipped in the lines **below** too. Only that exact address: other pages of the site, and `https://`, are still captured. |
| `--http://dr.dk` | Every address on `dr.dk` and its subdomains (`www.dr.dk`, `members.dr.dk`, ...) is skipped, **anywhere** in the list, also above this line. `http` or `https`, a path and a leading `www.` in the rule make no difference. |

A `-` rule must be at the start of its line; `--` works anywhere in a line. Either way nothing else on that line is captured. A dash followed by a space (`- http://...`) is an ordinary bullet, and its URL is captured. The rules also cover lists read with `-f` on a `#Switches` line (from the `-` line on, or everywhere for `--`), but not URLs typed on the command line.

The password and login are held in memory while pagecap runs. Nothing is saved for the next run, unless you ask for it with [`-k`](#kept-logins--k).

### Manual login

```powershell
python pagecap.py -m https://site/page
```

The URL is optional: `python pagecap.py -m` opens an empty browser window, where you type the address yourself. A browser window opens. Log in there, then press Enter in PowerShell. With one URL, that captures the page shown in the newest tab, named after its address. With several URLs or `-f`, it captures the whole list. Instead of Enter you can type **l** and the name of a [list file](#switches-inside-a-list-file) to capture that list with the login you just made, or **q** to quit.

Use `-m` for two-step logins, single sign-on and one-time codes.

### Kept logins (`-k`)

By default nothing is saved when pagecap ends, so you log in again next time. `-k NAME` keeps the login (the cookies) for the next run:

```powershell
python pagecap.py -m -k work https://site/page     # log in by hand in the window; kept when the run ends
python pagecap.py -k work -f urls.txt               # later: already logged in, no window needed
python pagecap.py -z work                           # delete the kept login
```

- **NAME is a label you choose** (up to 40 letters, digits, `_`, `.` or `-`). It is not the username or the site. Each name is a separate login, so `-k work` and `-k home` can hold two accounts. Use the same name again to use it, and to refresh it.
- The login is saved when the run ends (and after each capture, so closing the window by hand does not lose it). `-u` works too: `-u NAME -k work` logs in and keeps the result.
- Only the cookies and local storage of the sites the window went to are kept, so other sites it happened to load are not. A sign-in service on another domain counts if the window went to it, as it does in a manual login. Sites kept earlier stay kept.
- It is encrypted with Windows DPAPI, so only your Windows user on this computer can read it, and it is decrypted only in memory. It lives in `.pagecap\logins` in your user folder, never in the output folder. **Other systems than Windows have no DPAPI:** there `-k` warns that the cookies would be stored as plain text (readable only by you, mode 600, but not encrypted) and asks: **1** continue with unencrypted cookies, **2** continue without keeping or using login cookies, **3** abort the run. No answer (no terminal) aborts. The question is asked at the start of every run with `-k`, because `-k` covers the whole run, not one host. `-z` needs no question. Passwords are never kept, but the cookies are as good as the login while they last: a program running as you can use DPAPI too. Delete a login you no longer need with `-z`.
- A kept login is for the login the run starts with; it is not used for a login given on a `#Switches` line, and `-k` and `-z` are ignored on such a line. Cookies expire, and sites may end a session at any time; then log in again with `-m -k NAME`.

### Disclaimers and other first pages (`-b`)

Some sites show a page you must accept before you are let in. Start with `-b` (it includes `-m`) and give a list. At the first URL of each new site, pagecap opens it in the window and waits. Do what the site asks, then press **Enter** to capture, **s** to skip that site, or **q** to quit. pagecap captures the page the window shows and then the requested URL, if that is another page. The rest of that site's URLs are captured without asking, as the cookie from your click carries over. A site counts as the same if its host name is the same or a sub domain of it (`x.com`, `www.x.com`). The site of the first URL is the one you log in to before the first Enter. Pages skipped by `-x` are not asked about. If the site asks again on every page, `-b` cannot help.

### What to do next

After capturing, pagecap asks (unless `-s` is given):

- **q** quits.
- **l** loads a list file.
- **u** asks for a URL and captures it.
- **p** captures the page shown in the browser window (only with `-m`).

The login carries over. When input is not a terminal (in a script that pipes input, say), pagecap exits instead of asking, unless `-i` or `-m` is given. Use `-s` in scripts and scheduled tasks, where nobody is there to answer:

```powershell
python pagecap.py -s -f urls.txt
```

With `-m -s` you still press Enter once, after logging in. `-s` does not hide messages, and a password or install question is still asked if one is needed.

### Very tall pages

Pages are cut off at 30,000 px unless `-n` is given.

```powershell
python pagecap.py -n https://site/page
```

```powershell
python pagecap.py -n 20000 https://site/page
```

- **`-n` alone** saves the whole page as one picture. Many viewers have trouble opening very tall pictures, and pagecap warns about it. A JPG cannot be taller than 65,535 px, so a page taller than 65,000 px is saved in parts of 65,000 px (`name-part01.jpg`, ...) with a note; use `-g p` to get one PNG. Above 150,000 px a PNG has to be joined from slices, which needs Pillow; pagecap offers to install it.
- **`-n PX`** saves the whole page as `name-part01.jpg`, `name-part02.jpg`, and so on, each at most PX px high (at least 100). A page that fits in one chunk keeps its normal name.

Even with `-n`, pagecap stops at 1,000,000 px, because some pages keep growing for as long as you scroll.

### Text, OCR and PDF

These add files named like the picture (`name.txt`, `name.pdf`). When any of them is given, no picture is saved unless you also give `-g j` (JPG) or `-g p` (PNG); without them a JPG is always saved. (`-i` was already taken by `--interactive`.) Existing files are never overwritten, as for JPG files. A page saved in chunks still gets one text file and one PDF. With `-x`, files that already exist are not made again, but missing ones are: if the JPG exists and you ask for `-g -t -e`, only the text file and the PDF are saved.

- **`-t`** saves the text of the page exactly as the browser has it, without OCR.
- **`-c`** is for pages with text inside pictures that `-t` does not give. It saves the text, and then reads each picture on the page that is big enough to hold text (at least 40 px, at most 100 per page) and puts what it finds at the picture's place, as `[image text: name]`. It uses [RapidOCR](https://pypi.org/project/rapidocr-onnxruntime/), which pagecap offers to install the first time. It reads the pictures one by one, not the whole screenshot, so a very tall page is no problem. The text is read as Chinese and English; other languages come out less well.
- **`-e`** saves a PDF made by the browser itself, so its text can be selected and its links can be clicked. It looks like the page on a screen, not like a printout. A page taller than about 18,000 px is cut into several PDF pages. `-l` leaves the links out (they look the same but cannot be clicked). With `-m`, Chromium cannot print from the window you log in in, so pagecap opens the page again in a hidden browser that has your login cookies (kept in memory) and prints that. Some sites show a hidden browser something else, such as a "verifying you are not a bot" page. So the first PDF of each site is checked: if the words in it hardly match those of the page in your window (less than half), it is not saved, a warning is printed, and no more PDFs are made for that site. The host name is added to `.pagecap-nopdf.txt` in your home folder, so later runs skip PDFs for it without trying; delete its line to try again. The picture and the text file come from your window, so they are not affected. If `-e` is the only output asked for, such a page then gives no file at all and is reported as failed; add `-g j` or `-g p` to get the picture. A page whose content depends on what you did in the window (a form you filled in, say) may also differ from what you see.

If one of these fails, the picture (if one is saved) is kept, and the error is reported (and logged, with `-f`).

```powershell
python pagecap.py -t -e https://site/page
```

### Delay and skipping

`-d X` waits X seconds (decimals are fine) before each capture except the first, which is kind to servers that limit how fast you may fetch pages.

`-x` checks the output folder before the page is even loaded, so a long list can be run again to fetch only what is missing. If every file asked for (the picture, `-t` text, `-e` PDF) exists, the page is skipped. If only some exist, the page is loaded and just the missing kinds are saved, with a note saying which. A page saved in chunks counts as having its picture if any `name-partNN` file of the right format exists. Skipped pages are reported and are not counted as failures. Without `-x`, an existing file is never overwritten but a new `-2` file is written.

```powershell
python pagecap.py -x -d 2 -s -o shots -f urls.txt
```

### List files

A list file (`-f`, or **l** at a prompt) is plain text. pagecap reads only the addresses in it: every word that starts with `http://`, `https://` or `file://`, one or several per line, so the file may also hold notes or whole sentences. Lines without an address are skipped silently, and so are lines that start with `#` (comments). A full stop, comma or closing bracket right after an address is not part of it. Lines with a bare address such as `example.com/page` are skipped too, since the scheme is what marks an address; write `https://example.com/page`. An address must not contain spaces (write `%20`). A word that starts like an address but is not usable (`http:/x`, `http://`) is reported and skipped, and goes in the error log. An address listed twice is captured once, with a note. This suits the files made by `linkcap -a -d`. If a file has no address at all, pagecap stops with an error.

### Switches inside a list file

A line starting with `#Switches` gives switches for the lines below it, as if pagecap had been started with just those switches:

```
https://site/a
#Switches -x -d 5
https://site/b
https://site/c
#Switches
https://site/d
#Switches -s
https://site/e
```

- `a` and `d` use the switches pagecap was started with. `b` and `c` are captured with `-x -d 5` (the start switches are not added to these, so the delay is 0 if `-d` is not repeated; only the output folder and login are kept).
- `#Switches` alone goes back to the switches pagecap was started with.
- All switches work on a `#Switches` line, except `-m`, `-b`, `-k` and `-z`, which are ignored (the browser and its login are chosen when pagecap starts). The same goes for a list given with `-f` when starting, one loaded with **l** at the menu, and one loaded at the first prompt with `-m`.
- `-o`, `-u` and `-p` keep the values from the start unless the line gives others. With `-u`, a new browser session is started for these lines, and the password is only offered to the site of the first URL after it (as at the start). Without `-p` you are asked for the password when the file is read, before anything is captured. With `-m` on the start line, `-u` and `-p` are ignored, since you log in yourself.
- URLs on a `#Switches` line are captured first, with that line's switches. `-f FILE` reads another list at that place (a list that includes itself is skipped); it is processed with the line's switches, and goes back to them when it ends.
- `-s` and `-i` only count on the last `#Switches` line of the main list, so that they cannot end the batch early. With `-s` pagecap exits after the list instead of asking what next; with `-i` it asks what next even if input is not a terminal.
- If `-g`, `-o`, `-w` or `-d` has no value (on a `#Switches` line or the command line), pagecap stops and asks for it before it captures anything. A wrong answer is asked again; with no answer (Ctrl+C, or no more input) the run ends.
- A `#Switches` line that cannot be read for another reason is reported (passwords left out) (and goes in the error log) and the lines below keep the previous switches. Other lines starting with `#` are comments.

### Images that do not load

If some images have not finished loading after 10 seconds, pagecap warns. With `-r` it also asks, before saving the page:

```
Not all images were loaded during capture. Do you want to retry (y/n)?
```

`y` loads the page again and captures it again; `n` saves it as it is. It asks for single URLs, several URLs on the command line, and lists loaded with **l** at the menu (once for each page with the problem). It never asks for the list given with `-f` when starting, or with `-s`, or when input is not a terminal: there the answer is taken to be no.

### Error log

With `-f` (a batch run), pagecap writes the errors of the run to `pagecap-errors-YYYYMMDD-HHMMSS.log` in the output folder, one per line: URLs that could not be used and pages that failed. No file is made if nothing went wrong, or without `-f`. Passwords are masked, and an existing log is never replaced.

### File names

The name is the URL without `https://` or `http://`, with `/` turned into `-`. Characters that Windows does not allow (`: ? * " < > | \`) also become `-`. Very long names are shortened and given a short hash. Names Windows reserves, such as `con`, get a `_` in front.

### Logins

With `-u`, two kinds are handled:

- **HTTP authentication** (the browser's own password box). The password is only sent to the exact scheme, host and port in the first URL, so give the address the site really uses (for example with `www.`).
- **A login form** with username and password on the same page. pagecap fills it in, then goes back to your URL. The form has to be shown when you open that URL, or be redirected to on the same host or a parent or sub domain of it.

Not handled by `-u`: two-step forms (username first, password on the next page), single sign-on on another domain, one-time codes and CAPTCHAs. Try `-m` for these.

A password given with `-p` can be seen in your shell history and the process list. Using `-u` alone and typing it at the prompt avoids that.

## linkcap: collect links from the clipboard

`linkcap.py` is a small companion that needs nothing but Python. While it runs, every link you copy is appended to `linkcap.txt` (one per line), which you can then give to pagecap with `-f`.

```
python linkcap.py
python linkcap.py -o -f mylinks.txt
```

| Switch | Meaning |
| --- | --- |
| `-f FILE`, `--file` | File to append to (default `linkcap.txt`). |
| `-o`, `--overwrite` | Remove the file first if it exists. Without it, new links are added to the end. |
| `-d`, `--detect` | Also find links inside copied text (a paragraph, an email, a page of notes). Every link in it is saved; a full stop, comma or closing bracket right after a link is not part of it. |
| `-a`, `--all` | Save all copied text, not only links. With `-d` as well, the links found in the text are repeated on lines of their own after it (not when the text is only links). |
| `-h`, `--help` | Show the help. |
| `-v`, `--version` | Show the version. |

Switches work in upper and lower case (`-O`, `--Overwrite`) and can be combined or attached like in Unix tools: `-od`, `-fnotes.txt`, `--file=notes.txt`.

- Without `-d`, only text that is a link (or several links, one per line) is saved; other copied text is ignored. Links copied before it started are ignored.
- A link already saved in the same run is not saved twice.
- It checks that the file can be written before it starts. If the file becomes locked or read-only while it runs, it warns once, keeps the links and saves them when writing works again.
- Stop with Ctrl+C.

## When something is wrong

- A URL that cannot be used is reported and skipped; the other pages are still captured.
- A page that cannot be loaded (unknown host, refused connection, file download, and so on) is reported with its URL.
- With `-f`, the errors are also written to an [error log](#error-log) in the output folder.
- The output folder is checked before you are asked for a password.
- Ctrl+C stops the run.

The exit code is 0 when everything was captured, 1 when something failed, 2 for a mistake in the switches, and 130 after Ctrl+C.

## Limits

- Pages are rendered 1200 pixels wide unless `-w` is given, and cut off at 30,000 pixels high unless `-n` is given.
- Cookie banners and popups appear in the picture.
- Panels that scroll inside the page are not expanded, only the page itself.
- Some sites block automated browsers, also with `-m`.
- The picture's text cannot be selected or searched. Use `-t`, `-c` or `-e` for that.
