#!/usr/bin/env python3
"""pagecap - save a whole web page, including the parts below the fold, as one picture."""

import argparse
import contextlib
import getpass
import hashlib
import importlib
import io
import json
import os
import re
import subprocess
import struct
import sys
import time
from collections import namedtuple
from datetime import datetime
import zlib
from urllib.parse import urlsplit

__version__ = "3.7.0"

WIDTH, HEIGHT = 1200, 900   # default page width, and the window height
MIN_WIDTH, MAX_WIDTH = 100, 10000
MAX_HEIGHT = 30000          # default cut-off
SAFE_HEIGHT = 150000        # Chromium renders one PNG screenshot correctly at least this far
MAX_JPG_HEIGHT = 65000      # a JPEG cannot be taller than 65,535 px
JPG_QUALITY = 90            # 1 to 100
RUNAWAY_HEIGHT = 1000000    # even without a limit, stop pages that never end
MIN_CHUNK = 100
PDF_SIMILARITY = 0.5        # below this share of the same words, a PDF is not the page that was seen
MIN_OCR_SIZE = 40           # px; smaller images are icons, not text
MAX_OCR_IMAGES = 100        # per page
MAX_PDF_PAGE = 18000        # px; Chromium cannot make a PDF page taller than about 200 in
MAX_NAME = 200              # characters, before the extension
MAX_PATH = 240              # keeps clear of the Windows limit of 260
LOAD_TIMEOUT = 60000        # milliseconds
SETTLE_TIMEOUT = 10000
LOGIN_TIMEOUT = 15000
SHOT_TIMEOUT = 180000

# A visible scrollbar would take 15 px off the width of the page.
BROWSER_ARGS = ["--hide-scrollbars"]

INSTALL_OCR = [sys.executable, "-m", "pip", "install", "rapidocr_onnxruntime"]
INSTALL_PACKAGE = [sys.executable, "-m", "pip", "install", "playwright>=1.40"]
INSTALL_PILLOW = [sys.executable, "-m", "pip", "install", "Pillow"]
INSTALL_BROWSER = [sys.executable, "-m", "playwright", "install", "chromium"]

# The settings that a "#Switches" line in a list file can change.
Options = namedtuple("Options", "delay exclude nolimit retry width output login pdf text ocr links image")
SWITCHES_LINE = re.compile(r"#switches(\s|$)", re.IGNORECASE)

# Sites for which a PDF with -m turned out to be another page than the one in the window
# (a bot check, say), one host per line. The environment variable is for testing.
NOPDF_FILE = os.environ.get("PAGECAP_NOPDF_FILE") or os.path.join(
    os.path.expanduser("~"), ".pagecap-nopdf.txt")

# Kept logins (-k): one encrypted file per name, in the user's profile and never in the output
# folder. The environment variable is for testing.
LOGIN_DIR = os.environ.get("PAGECAP_LOGIN_DIR") or os.path.join(
    os.path.expanduser("~"), ".pagecap", "logins")
LOGIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")
LOGIN_ENTROPY = b"pagecap kept login"     # DPAPI extra secret: ties the file to this program

# Names Windows reserves for devices, whatever the extension.
RESERVED_NAMES = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)")

# What the browser's error codes mean.
BROWSER_ERRORS = {
    "ERR_NAME_NOT_RESOLVED": "no server has that name; check the spelling",
    "ERR_CONNECTION_REFUSED": "the server refused the connection",
    "ERR_CONNECTION_TIMED_OUT": "the server did not answer",
    "ERR_CONNECTION_RESET": "the connection was broken off",
    "ERR_CONNECTION_CLOSED": "the connection was broken off",
    "ERR_EMPTY_RESPONSE": "the server sent nothing back",
    "ERR_ADDRESS_UNREACHABLE": "the address cannot be reached",
    "ERR_ADDRESS_INVALID": "that is not a usable address",
    "ERR_INTERNET_DISCONNECTED": "there is no network connection",
    "ERR_CERT": "the site's security certificate is not trusted",
    "ERR_SSL": "a secure connection could not be made",
    "ERR_TOO_MANY_REDIRECTS": "the page redirects endlessly",
    "ERR_UNSAFE_PORT": "the browser does not allow that port",
    "ERR_FILE_NOT_FOUND": "there is no such file",
    "Download is starting": "that address is a file download, not a web page",
}

# Scroll through the page so lazy-loaded content gets fetched.
SCROLL_JS = """async (maxHeight) => {
    const root = document.documentElement;
    const pause = () => new Promise(done => setTimeout(done, 150));
    document.querySelectorAll('img[loading=lazy]').forEach(img => img.loading = 'eager');
    for (let y = 0; y < Math.min(root.scrollHeight, maxHeight); y += window.innerHeight * 0.8) {
        window.scrollTo({top: y, behavior: 'instant'});
        await pause();
    }
    window.scrollTo({top: 0, behavior: 'instant'});
    await pause();
}"""

# The text of the page. With images, a marker is put after each image big enough to hold
# text, so that the text found in it can be put at the right place; the markers are removed again.
TEXT_JS = """([withImages, minSize, maxImages]) => {
    const marks = [], images = [];
    if (withImages) {
        [...document.images].forEach((img, index) => {
            const box = img.getBoundingClientRect();
            if (images.length >= maxImages || !img.complete || !img.naturalWidth
                    || box.width < minSize || box.height < minSize
                    || getComputedStyle(img).visibility === 'hidden') return;
            const mark = document.createElement('div');
            mark.textContent = '@@IMAGE' + images.length + '@@';
            img.after(mark);
            marks.push(mark);
            images.push({index: index, alt: img.alt || '', src: img.currentSrc || img.src});
        });
    }
    const text = document.body ? document.body.innerText : '';
    marks.forEach(mark => mark.remove());
    return {text: text, images: images};
}"""

# Without links in the PDF: links keep their looks but cannot be clicked.
NO_LINKS_JS = """() => document.querySelectorAll('a[href]').forEach(a => {
    const style = getComputedStyle(a);
    a.style.color = style.color;
    a.style.textDecoration = style.textDecoration;
    a.removeAttribute('href');
})"""

IMAGES_DONE_JS = "() => [...document.images].every(img => img.complete)"

# Set by load_playwright(), so that a missing package can be dealt with.
PlaywrightError = PlaywrightTimeout = sync_playwright = None


class CaptureError(Exception):
    """This page could not be captured."""


class FatalError(Exception):
    """The run cannot go on."""


class LoginError(FatalError):
    """Logging in failed. Trying again for the next page could lock the account."""


def warn(message):
    print(f"pagecap: {message}", file=sys.stderr)


def ask(prompt):
    """input() that returns None when there is no answer to be had."""
    try:
        return input(prompt).strip()
    except (KeyboardInterrupt, EOFError):
        print()
        return None


# --- prerequisites ---------------------------------------------------------

def offer_install(missing, command):
    """Ask to run an install command. Return True if it succeeded."""
    # Quoted so that the shell does not read the ">" in "playwright>=1.40" as a redirect.
    shown = " ".join(f'"{part}"' if re.search(r"[\s<>&|]", part) else part for part in command)
    if os.name == "nt" and shown.startswith('"'):
        shown = "& " + shown            # PowerShell needs this before a quoted program
    warn(f"{missing} is not installed.")
    answer = ask("Install it now? [Y/n] ")
    if answer is None or answer.lower() not in ("", "y", "yes"):
        warn(f"to install it yourself, run:\n  {shown}")
        return False
    if subprocess.call(command) != 0:
        warn(f"the installation failed. The command was:\n  {shown}")
        return False
    return True


def load_playwright():
    """Import Playwright, offering to install it if it is missing."""
    global PlaywrightError, PlaywrightTimeout, sync_playwright
    for attempt in (1, 2):
        try:
            module = importlib.import_module("playwright.sync_api")
        except ImportError as error:
            if attempt == 2:
                warn(f"Playwright still cannot be loaded ({error}); try running pagecap again")
                return False
            if not offer_install("the Python package 'playwright'", INSTALL_PACKAGE):
                return False
            importlib.invalidate_caches()
        else:
            PlaywrightError = module.Error
            PlaywrightTimeout = module.TimeoutError
            sync_playwright = module.sync_playwright
            return True


def launch_browser(playwright, headless):
    """Start Chromium, offering to download it if it is missing."""
    try:
        return playwright.chromium.launch(headless=headless, args=BROWSER_ARGS)
    except PlaywrightError as error:
        message = str(error)
        if "Executable doesn't exist" in message:
            if offer_install("the Chromium browser that Playwright uses", INSTALL_BROWSER):
                return playwright.chromium.launch(headless=headless, args=BROWSER_ARGS)
            raise FatalError("cannot go on without the browser") from error
        if "missing dependencies" in message:
            raise FatalError("the system lacks libraries that Chromium needs; run:\n"
                             f"  {sys.executable} -m playwright install-deps chromium") from error
        raise


# --- URLs and files --------------------------------------------------------

def normalize_url(url):
    return url if "://" in url else "https://" + url


def without_credentials(url):
    return re.sub(r"(://)[^/?#]*@", r"\1", url)


def check_url(text):
    """Return the full URL for what the user wrote, or raise ValueError saying why not."""
    text = text.strip()
    if re.match(r"(?i)(https?|file):(?!//)", text):
        raise ValueError("expected // after the colon")
    url = normalize_url(text)
    try:
        parts = urlsplit(url)
        parts.port      # raises if the port is not a number in range
    except ValueError:
        raise ValueError("not a valid address") from None
    if parts.scheme.lower() not in ("http", "https", "file"):
        raise ValueError("only http, https and file addresses can be captured")
    if parts.scheme.lower() != "file":
        host = parts.hostname or ""
        if (not host or host.startswith(".") or ".." in host
                or re.search(r"[\s<>\"'{}|\\^`]", parts.netloc)):
            raise ValueError("not a valid address")
    # A trailing "/" (also at the end of a query) is ignored: the file name ignores it too.
    stripped = url.rstrip("/")
    return stripped if "://" in stripped and not stripped.endswith("://") else url


def image_name(url, limit=MAX_NAME, extension=".jpg"):
    """Name the file after the URL: no scheme or credentials, '/' becomes '-'."""
    name = without_credentials(url).split("://", 1)[1].rstrip("/")
    # Windows also forbids these characters in file names.
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).strip(" ").rstrip(" .")
    if RESERVED_NAMES.match(name):
        name = "_" + name
    if len(name) > limit:
        digest = hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:8]
        name = f"{name[:limit - 9]}-{digest}"
    return (name or "page") + extension


def prepare_output(directory):
    """Create the output folder if needed and make sure files can be written there."""
    os.makedirs(directory, exist_ok=True)
    probe = os.path.join(directory, f".pagecap-{os.getpid()}.test")
    with open(probe, "wb"):
        pass
    os.remove(probe)


def write_image(directory, name, image):
    """Write image under name, or name-2, name-3... Existing files are never replaced."""
    partial = os.path.join(directory, f".pagecap-{os.getpid()}.part")
    try:
        with open(partial, "wb") as handle:
            handle.write(image)
        stem, extension = name[:-4], name[-4:]
        for number in range(1, 10000):
            target = os.path.join(directory, name if number == 1 else f"{stem}-{number}{extension}")
            try:
                open(target, "xb").close()      # claims the name
            except FileExistsError:
                continue
            except PermissionError:
                if os.path.isdir(target):       # a folder has the name
                    continue
                raise
            try:
                os.replace(partial, target)
            except OSError:
                os.remove(target)
                raise
            return target
        raise CaptureError(f"too many files are already called {stem}")
    finally:
        if os.path.exists(partial):
            os.remove(partial)


URL_IN_TEXT = re.compile(r"(?i)\b(?:https?:\S*|file://\S*)")


def trim_link(link):
    """Drop punctuation that ends a sentence, or a bracket that closes around the link."""
    pairs = {")": "(", "]": "[", "}": "{", ">": "<"}
    while link:
        last = link[-1]
        if last in ".,;:!?'\"*":
            link = link[:-1]
        elif last in pairs and link.count(last) > link.count(pairs[last]):
            link = link[:-1]    # "(see https://x.com/a)", but ".../Foo_(bar)" stays
        else:
            break
    return link


def urls_in_line(line):
    """The addresses in a line of a list file: every word that starts with http:, https: or
    file://. Anything else in the line is ignored, so a list may hold other text. A word that
    starts like an address but is not a good one is returned too, to be reported."""
    return [trim_link(found) for found in URL_IN_TEXT.findall(line)]


# A dash written directly against an address turns it into a rule about what not to capture.
# "- http://..." with a space is an ordinary bullet, and its address is captured.
SKIP_SITE = re.compile(r"(?i)(?<!\S)--(?=https?:|file://)")      # anywhere in the line
SKIP_URL = re.compile(r"(?i)^-(?=https?:|file://)")               # at the start of the line


def url_key(url):
    """What two checked URLs are compared by: scheme and host ignore case, the rest does not."""
    parts = urlsplit(url)
    return parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower()).geturl()


def host_name(url):
    return (urlsplit(url).hostname or "").rstrip(".")


class Skips:
    """The "-URL" and "--URL" lines of a list file and the lists it includes."""

    def __init__(self):
        self.urls = set()       # "-URL": this address, in the lines below
        self.domains = set()    # "--URL": the whole domain, in every line
        self.count = 0

    def add(self, line, problems=None):
        """Take the rules of a line. Return False if it is an ordinary line."""
        sites = list(SKIP_SITE.finditer(line))
        marks = sites or list(filter(None, [SKIP_URL.match(line)]))
        if not marks:
            return False
        # Only an address written against the dashes is a rule; the rest of the line is ignored.
        for mark in marks:
            text = trim_link(URL_IN_TEXT.match(line, mark.end()).group())
            try:
                url = check_url(text)
                if not sites:
                    self.urls.add(url_key(url))
                    continue
                domain = host_name(url)
                if not domain:
                    raise ValueError("it has no host name to skip")
                self.domains.add(domain[4:] if domain.startswith("www.") else domain)
            except ValueError as error:
                warn(f"ignoring the rule for {text!r}: {error}")
                if problems is not None:
                    problems.append(f"{text}: {error}")
        return True

    def wanted(self, text, urls=True, domains=True):
        try:
            url = check_url(text)
        except ValueError:
            return True         # filter_urls() reports it
        host = host_name(url)
        skipped = (urls and url_key(url) in self.urls) or (domains and any(
            host == domain or host.endswith("." + domain) for domain in self.domains))
        self.count += skipped
        return not skipped


def without_blocks(lines, path):
    """lines without the blocks from a "---" line up to and including the next one."""
    kept, opened = [], None
    for number, line in enumerate(lines, 1):
        if line.startswith("---"):
            opened = None if opened else number
        elif not opened:
            kept.append(line)
    if opened:
        warn(f"note: {path}: the --- on line {opened} is never closed, "
             "so everything after it is ignored")
    return kept


def read_url_file(path):
    """The lines of a list file. Empty lines, comments (lines starting with #) and "---" blocks
    are skipped.

    "#Switches" lines are kept; see plan_list(). The URLs in a line are found by urls_in_line().
    """
    with open(path, "rb") as handle:
        data = handle.read()
    # Windows PowerShell's ">" writes UTF-16.
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = data.decode("utf-16" if utf16 else "utf-8-sig")
    if "\0" in text:
        raise ValueError("it is not a text file")
    lines = without_blocks([line.strip() for line in text.splitlines()], path)
    return [line for line in lines
            if line and (not line.startswith("#") or SWITCHES_LINE.match(line))]


def filter_urls(texts, problems=None):
    """Return the usable URLs, each once, and whether all of them were usable.

    Messages about the unusable ones are also added to the list problems, if given.
    """
    urls, good = [], True
    for text in texts:
        try:
            url = check_url(text)
        except ValueError as error:
            warn(f"skipping {text!r}: {error}")
            if problems is not None:
                problems.append(f"{text}: {error}")
            good = False
            continue
        if url in urls:
            warn(f"note: {without_credentials(url)} is listed twice; capturing it once")
        else:
            urls.append(url)
    return urls, good


def options_from(given, output=None, login=None):
    """The Options that the switches in given stand for. --ocr includes --text."""
    return Options(given.delay, given.exclude, given.nolimit, given.retry, given.width,
                   output, login, given.pdf, given.text or given.ocr, given.ocr, given.links, given.image)


Parsed = namedtuple("Parsed", "options silent interactive urls file")


def secrets_in(words):
    """The passwords a list of switches seems to contain, so that messages can leave them out."""
    found = []
    for position, word in enumerate(words):
        following = words[position + 1] if position + 1 < len(words) else None
        if re.fullmatch(r"-[a-zA-Z]*[pP]|--password", word) and following:
            found.append(following)
        elif word.startswith("--password="):
            found.append(word.split("=", 1)[1])
        elif re.fullmatch(r"-[pP].+", word):
            found.append(word[2:])
    return found


def list_switches(line, manual):
    """Read a "#Switches" line. Raises ValueError, without the password in it, if it is wrong.

    -m is ignored, and -u and -p when the browser is one that the user logs in to by hand.
    """
    words = line.split()[1:]
    if not words:
        return Parsed(None, False, False, [], None)     # None: as the run was started
    secrets = secrets_in(words)
    shown = line
    for secret in secrets:
        shown = shown.replace(secret, "***")
    words = ask_values(words, repr(shown))
    parser = build_parser(QuietParser)
    parser.set_defaults(output=None)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            given = parser.parse_intermixed_args(add_default_chunk(words))
    except SystemExit:
        raise ValueError("these switches cannot be used here") from None
    except ValueError as error:
        message = str(error)
        for secret in secrets:
            message = message.replace(secret, "***")
        raise ValueError(message) from None
    if given.silent and given.interactive:
        raise ValueError("-s cannot be used with -i")
    if given.password is not None and given.user is None:
        raise ValueError("-p needs -u")
    if given.manual or given.browse:
        warn("note: -m and -b are ignored on a #Switches line")
    if given.keep_login or given.forget_login:
        warn("note: -k and -z are ignored on a #Switches line")

    login = None
    if given.user is not None and manual:
        warn("note: -u and -p are ignored on a #Switches line when you log in yourself (-m)")
    elif given.user is not None:
        password = given.password
        if password is None:
            try:
                password = getpass.getpass(f"Password for {given.user} (#Switches line): ")
            except EOFError:
                raise ValueError("no password given") from None
        login = (given.user, password)
    if given.output is not None:
        try:
            prepare_output(given.output)
        except OSError as error:
            raise ValueError(f"cannot write to {os.path.abspath(given.output)}: "
                             f"{error.strerror or error}") from None
    # As if pagecap had been started with just these switches. The output folder and the login
    # are those of the start unless the line gives others.
    options = options_from(given, given.output, login)
    return Parsed(options, given.silent, given.interactive, given.urls, given.file)


def plan_list(lines, base, problems=None, manual=False, seen=(), start=None, skips=None):
    """Split the lines of a list file into (text, Options) pairs.

    Also say whether the last "#Switches" line asked for -s, and for -i. Each "#Switches" line
    sets the options of the lines below it; "#Switches" alone goes back to base. URLs and -f on
    a "#Switches" line are captured first. -s and -i only count on the last "#Switches" line of
    the file given at the start, so that they cannot end the batch early. A "-URL" line leaves
    that URL out of the lines below it; "--URL" leaves its domain out of the whole list.
    """
    outermost = skips is None
    skips = skips or Skips()
    last = max((n for n, line in enumerate(lines) if SWITCHES_LINE.match(line)), default=None)
    pairs, options, silent, interactive = [], start or base, False, False
    for number, line in enumerate(lines):
        if not SWITCHES_LINE.match(line):
            if not skips.add(line, problems):
                pairs += [(text, options) for text in urls_in_line(line) if skips.wanted(text, domains=False)]
            continue
        shown = line
        for secret in secrets_in(line.split()[1:]):
            shown = shown.replace(secret, "***")
        try:
            parsed = list_switches(line, manual)
        except ValueError as error:
            warn(f"ignoring {shown!r}: {error}")
            if problems is not None:
                problems.append(f"{shown}: {error}")
            continue
        options = parsed.options or base
        pairs += [(text, options) for text in parsed.urls if skips.wanted(text, domains=False)]
        if parsed.file:
            pairs += plan_file(parsed.file, base, problems, manual, seen, options, skips)
        for asked, name in ((parsed.silent, "-s"), (parsed.interactive, "-i")):
            if not asked:
                continue
            if number != last or len(seen) > 1:
                warn(f"note: {name} is only used on the last #Switches line of the main list; "
                     "ignored here")
            elif name == "-s":
                silent = True
            else:
                interactive = True
    if outermost:       # only now are all the "--" lines known
        pairs = [pair for pair in pairs if skips.wanted(pair[0], urls=False)]
        if skips.count:
            warn(f"note: {skips.count} address(es) left out because of - or -- lines")
    return pairs, silent, interactive


def plan_file(path, base, problems, manual, seen, start, skips):
    """The (text, Options) pairs of a list file named by -f on a "#Switches" line."""
    key = os.path.normcase(os.path.realpath(path))
    if key in seen:
        warn(f"skipping {path}: the list includes itself")
        return []
    try:
        lines = read_url_file(path)
    except (OSError, ValueError) as error:
        warn(f"cannot read {path}: {error}")
        if problems is not None:
            problems.append(f"cannot read {path}: {error}")
        return []
    return plan_list(lines, base, problems, manual, seen + (key,), start, skips)[0]


def filter_pairs(pairs, problems=None):
    """filter_urls() for (text, Options) pairs. Return the URLs, their Options and good."""
    urls, good = filter_urls([text for text, _ in pairs], problems)
    options = {}
    for text, each in pairs:
        try:
            options.setdefault(check_url(text), each)
        except ValueError:
            pass
    return urls, options, good


# --- kept logins -----------------------------------------------------------

def login_name(text):
    """argparse type for -k and -z: letters, digits, _ . - only, so it is safe as a file name."""
    if not LOGIN_NAME.fullmatch(text):
        raise argparse.ArgumentTypeError(
            "use up to 40 letters, digits, _ . or - (it names the file the login is kept in)")
    return text


def dpapi(data, protect):
    """Encrypt or decrypt data with Windows DPAPI: only this Windows user can read the result.

    Raises OSError if Windows refuses (a file from another user or computer, or a damaged one).
    """
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    def blob_of(raw):
        buffer = ctypes.create_string_buffer(raw, len(raw))
        return Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p)), buffer

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    source, keep_source = blob_of(data)
    entropy, keep_entropy = blob_of(LOGIN_ENTROPY)
    result = Blob()
    # 1 = CRYPTPROTECT_UI_FORBIDDEN: never ask anything
    if not function(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1,
                    ctypes.byref(result)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def encrypting():
    """Are kept logins encrypted? Only with Windows DPAPI; elsewhere they are plain text, and
    only if the user agreed (run()). The variable is for testing the plain text path."""
    return os.name == "nt" and not os.environ.get("PAGECAP_PLAIN_LOGINS")


def login_path(name):
    return os.path.join(LOGIN_DIR, name + ".login")


def read_login(name):
    """The kept login called name (Playwright's storage state), or None if there is none."""
    path = login_path(name)
    try:
        with open(path, "rb") as handle:
            blob = handle.read()
    except FileNotFoundError:
        return None
    except OSError as error:
        warn(f"warning: cannot read the kept login {name}: {error.strerror or error}")
        return None
    try:
        return json.loads((dpapi(blob, protect=False) if encrypting() else blob).decode("utf-8"))
    except (OSError, ValueError) as error:
        warn(f"warning: the kept login {name} cannot be read (it belongs to another user, or is "
             f"damaged), so it is not used: {error}. Remove it with -z {name}")
        return None


def write_login(name, state):
    """Keep state, encrypted. Written to a temporary file first, so a failure loses nothing."""
    os.makedirs(LOGIN_DIR, mode=0o700, exist_ok=True)
    path = login_path(name)
    temporary = path + ".tmp"
    data = json.dumps(state).encode("utf-8")
    # Plain text (not Windows): only the owner may open the file.
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(dpapi(data, protect=True) if encrypting() else data)
    os.replace(temporary, path)


def forget_login(name):
    """Delete the kept login called name. Return False if there was none."""
    try:
        os.remove(login_path(name))
        return True
    except FileNotFoundError:
        return False


def state_for_hosts(state, hosts):
    """The cookies and local storage in state that belong to hosts (or their sites), no others:
    a kept login must not pick up the cookies of every site the window happened to load."""
    def wanted(host):
        host = host.lstrip(".").lower()
        return any(related_hosts(host, other) for other in hosts)
    return {"cookies": [cookie for cookie in state.get("cookies", []) if wanted(cookie["domain"])],
            "origins": [origin for origin in state.get("origins", [])
                        if wanted(host_of(origin.get("origin", "")))]}


# --- browser ---------------------------------------------------------------

def related_hosts(a, b):
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def same_page(a, b):
    """Are these the same address, apart from a #fragment and a final /?"""
    return a.split("#")[0].rstrip("/") == b.split("#")[0].rstrip("/")


def settle(page):
    """Wait for the network to go quiet, but not forever."""
    try:
        page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT)
    except PlaywrightTimeout:
        pass


def goto(page, url):
    response = page.goto(url, wait_until="load", timeout=LOAD_TIMEOUT)
    settle(page)
    return response


def password_fields(page):
    return page.locator("input[type=password]:not([autocomplete=new-password]):visible")


def host_of(url):
    return urlsplit(url).hostname or ""


def form_login(page, home, user, password):
    """Fill in and submit the login form that the page is showing."""
    here = host_of(page.url)
    if not related_hosts(here, host_of(home)):
        raise LoginError(f"the login form is on {here}, not {host_of(home)}; "
                         "credentials were not entered (try -m)")

    field = password_fields(page).first
    form = field.locator("xpath=ancestor::form[1]")
    scope = form if form.count() else page.locator("body")
    names = scope.locator(
        "input[autocomplete=username]:visible, input[type=email]:visible, "
        "input[type=text]:visible, input[type=tel]:visible, input:not([type]):visible")
    if not names.count():
        raise LoginError("found a password field but no username field (try -m)")

    names.first.fill(user)
    field.fill(password)
    button = scope.locator("button[type=submit]:visible, input[type=submit]:visible, "
                           "button:not([type]):visible")
    if form.count() and button.count():
        button.first.click()
    else:
        field.press("Enter")

    try:
        field.wait_for(state="hidden", timeout=LOGIN_TIMEOUT)
        page.wait_for_load_state("load", timeout=LOAD_TIMEOUT)
        settle(page)
    except PlaywrightTimeout:
        pass
    if password_fields(page).count():
        raise LoginError("login failed: the password field is still showing")


def asks_for_password(playwright, url):
    """True if the server wants HTTP authentication for url.

    The browser does not say whether it used the credentials, so ask again without them.
    """
    anonymous = playwright.request.new_context()
    try:
        return anonymous.get(url, timeout=SETTLE_TIMEOUT).status == 401
    except PlaywrightError:
        return True     # cannot tell, so do not warn
    finally:
        anonymous.dispose()


def load_page_fully(page, limit):
    """Scroll through the page down to limit.

    Return the page's width and height, and whether some images had not finished loading.
    """
    page.evaluate(SCROLL_JS, limit)
    settle(page)
    incomplete = False
    try:
        page.wait_for_function(IMAGES_DONE_JS, timeout=SETTLE_TIMEOUT)
    except PlaywrightTimeout:
        warn("warning: some images had not finished loading")
        incomplete = True
    width, height = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
    return width, height, incomplete


def shoot(page, width, top, height, fmt="jpg"):
    """Bytes (JPG or PNG) of one horizontal slice of the page."""
    options = {"type": "jpeg", "quality": JPG_QUALITY} if fmt == "jpg" else {"type": "png"}
    return page.screenshot(full_page=True, timeout=SHOT_TIMEOUT, **options,
                           clip={"x": 0, "y": top, "width": width, "height": height})


def png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data)))


def stitch(page, width, height):
    """One PNG of a page too tall for a single screenshot, put together slice by slice."""
    try:
        image_module = importlib.import_module("PIL.Image")
    except ImportError:
        if not offer_install("Pillow (needed to join a picture this tall)", INSTALL_PILLOW):
            raise CaptureError("cannot make one PNG of this page without Pillow; "
                               "use -n PX to save it in chunks") from None
        importlib.invalidate_caches()
        image_module = importlib.import_module("PIL.Image")
    image_module.MAX_IMAGE_PIXELS = None    # these are our own screenshots

    compressor = zlib.compressobj()
    data = []
    for top in range(0, height, MAX_HEIGHT):
        tile = image_module.open(io.BytesIO(
            shoot(page, width, top, min(MAX_HEIGHT, height - top), "png"))).convert("RGB")
        pixels, row = tile.tobytes(), tile.width * 3
        for offset in range(0, len(pixels), row):      # 0 = row stored unfiltered
            data.append(compressor.compress(b"\0" + pixels[offset:offset + row]))
    data.append(compressor.flush())
    header = struct.pack(">IIBBBBB", tile.width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", b"".join(data)) + png_chunk(b"IEND", b""))


# The OCR engine, once loaded, and whether it was found to be unavailable.
OCR_ENGINE = None
OCR_UNAVAILABLE = False


def ocr_engine():
    """The OCR engine (RapidOCR), offering to install it. None if there is none."""
    global OCR_ENGINE, OCR_UNAVAILABLE
    if OCR_ENGINE or OCR_UNAVAILABLE:
        return OCR_ENGINE
    for attempt in (1, 2):
        try:
            module = importlib.import_module("rapidocr_onnxruntime")
        except ImportError:
            if attempt == 2 or not offer_install("the OCR package 'rapidocr_onnxruntime'",
                                                 INSTALL_OCR):
                OCR_UNAVAILABLE = True
                warn("warning: no OCR; only the text of the page is saved")
                return None
            importlib.invalidate_caches()
        else:
            OCR_ENGINE = module.RapidOCR()
            return OCR_ENGINE


def ocr_text(engine, shot):
    """The text found in a picture, one line per line of text."""
    found, _ = engine(shot)
    return "\n".join(line[1] for line in found or [])


def page_text(page, ocr=False):
    """The text of the page; with ocr, the text found in its images is put in at their places."""
    engine = ocr_engine() if ocr else None
    data = page.evaluate(TEXT_JS, [engine is not None, MIN_OCR_SIZE, MAX_OCR_IMAGES])
    text = data["text"]
    for number, image in enumerate(data["images"]):
        found = ""
        try:
            shot = page.locator("img").nth(image["index"]).screenshot(timeout=15000)
            found = ocr_text(engine, shot)
        except (PlaywrightError, OSError, ValueError, RuntimeError) as error:
            warn(f"warning: no OCR of {image['src'][:80]}: {explain(error)}")
        label = image["alt"] or os.path.basename(urlsplit(image["src"]).path) or "image"
        block = f"[image text: {label}]\n{found}" if found.strip() else ""
        marker = f"@@IMAGE{number}@@"
        if marker in text:
            text = text.replace(marker, block)
        elif block:
            text += "\n\n" + block
    return text


def word_overlap(a, b):
    """The share of the words of two texts that both have, 0 to 1."""
    first, second = set(re.findall(r"\w+", a.lower())), set(re.findall(r"\w+", b.lower()))
    if not first and not second:
        return 1.0
    return len(first & second) / len(first | second)


def read_nopdf():
    """The hosts in the NOPDF_FILE."""
    try:
        with open(NOPDF_FILE, encoding="utf-8") as handle:
            lines = [line.split("#")[0].strip().lower() for line in handle]
    except (OSError, UnicodeError):
        return set()
    return {line for line in lines if line}


def remember_nopdf(host, overlap):
    try:
        with open(NOPDF_FILE, "a", encoding="utf-8") as handle:
            handle.write(f"{host}  # {datetime.now():%Y-%m-%d}: the PDF shared "
                         f"{overlap:.0%} of its words with the page in the window\n")
    except OSError as error:
        warn(f"cannot write {NOPDF_FILE}: {error.strerror or error}")


def page_pdf(page, links=True):
    """A PDF of the page as the browser shows it on a screen. Pages taller than Chromium allows
    in one PDF page are cut into several."""
    width, height = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
    page.emulate_media(media="screen")
    if not links:
        page.evaluate(NO_LINKS_JS)
    return page.pdf(width=f"{width}px", height=f"{min(height + 2, MAX_PDF_PAGE)}px",
                    print_background=True,
                    margin={"top": "0", "bottom": "0", "left": "0", "right": "0"})


def screenshots(page, nolimit=None, fmt="jpg"):
    """Return how many pictures the page needs, a generator of their bytes, and whether some
    images had not finished loading. fmt is "jpg" or "png", or None to only load the page."""
    unlimited, chunk = nolimit is not None, nolimit or None
    limit = RUNAWAY_HEIGHT if unlimited else MAX_HEIGHT
    width, height, incomplete = load_page_fully(page, limit)
    if not fmt:
        return 0, iter(()), incomplete
    if height > limit:
        hint = "" if unlimited else "; use -n to get all of it"
        warn(f"warning: page is {height} px tall, cut off at {limit}{hint}")
        height = limit

    if fmt == "jpg" and height > MAX_JPG_HEIGHT and (chunk is None or chunk > MAX_JPG_HEIGHT):
        chunk = MAX_JPG_HEIGHT      # one JPG cannot be taller
        warn(f"note: a JPG cannot be taller than {MAX_JPG_HEIGHT} px, so the page is saved "
             "in parts (use -g p for one PNG)")
    tallest = min(height, chunk or height)
    if tallest > MAX_HEIGHT:
        warn(f"warning: the picture is {tallest} px tall and may be difficult to open")

    if chunk is not None and height > chunk:
        tops = range(0, height, chunk)
        return (len(tops),
                (shoot(page, width, top, min(chunk, height - top), fmt) for top in tops),
                incomplete)

    def whole():
        if fmt == "png" and height > SAFE_HEIGHT:
            yield stitch(page, width, height)
        else:
            yield shoot(page, width, 0, height, fmt)
    return 1, whole(), incomplete


def part_names(directory, name, count):
    """Names for a page saved in several files, none of which exists yet."""
    if count == 1:
        return [name]
    base, extension, number = name[:-4], name[-4:], 1
    digits = max(2, len(str(count)))
    while True:
        stem = base if number == 1 else f"{base}-{number}"
        names = [f"{stem}-part{part:0{digits}}{extension}" for part in range(1, count + 1)]
        if not any(os.path.exists(os.path.join(directory, each)) for each in names):
            return names
        number += 1


def refusal(status, with_user):
    """Explain an HTTP 401 or 403."""
    if status == 401:
        hint = "check -u and -p" if with_user else "use -u, or -m to log in yourself"
        return f"the server wants a login (HTTP 401); {hint}"
    return ("the server refused the page (HTTP 403). This need not mean a wrong password: "
            "the login may be on another page, the site may block automated browsers, "
            "or the account may lack access. Try -m")


def explain(error):
    """Turn an exception into one readable line."""
    message = str(error)
    for code, meaning in BROWSER_ERRORS.items():
        if code in message:
            return meaning
    if PlaywrightTimeout and isinstance(error, PlaywrightTimeout):
        return "timed out waiting for the page"
    if isinstance(error, PlaywrightError or ()):
        return message.split("\n", 1)[0]    # leave out Playwright's call log
    return message


NO_PAGE_YET = "there is no page to capture yet: open one in the browser window"


class Session:
    """One browser for all the pages of a run, so that a login carries over.

    The password is only kept in memory; the browser profile is thrown away on exit.
    """

    def __init__(self, playwright, home, output, user=None, password=None, manual=False,
                 base=None, browse=False, keep=None):
        self.playwright = playwright
        self.keep = keep             # -k: the name of the kept login
        self.kept = None             # what was kept under that name (Playwright's storage state)
        self.last_state = None       # the newest copy of the login of the window, for saving
        self.seen_hosts = set()      # sites that the window went to: only their cookies are kept
        # None for output and login means "as the run was started".
        self.base = base
        self.base_output = output
        self.base_login = (user, password) if user is not None else None
        self.base_home = home
        self.stop = False            # a list asked for -s
        self.captured_before = False
        self.can_ask = False         # set by run_session(): is there someone to ask?
        self.problems = []           # what went wrong, for the error log
        self.manual = manual
        self.browse = browse         # -b: stop at the first page of each new site
        self.sites = []              # hosts that the user has been through (-b)
        self.skipped = []            # hosts that the user chose to skip (-b)
        self.quit = False            # the user answered q at a -b stop
        self.nopdf = read_nopdf() if manual else set()   # sites where PDFs do not work (-m)
        self.pdf_ok = set()          # sites where the first PDF matched the window
        self.pdf_told = set()        # sites that the user has been told are skipped
        self.secrets = {password} if password else set()    # to keep out of messages
        self.browser = launch_browser(playwright, headless=not manual)
        self.user, self.password, self.home = user, password, home
        if keep:
            self.kept = read_login(keep)
            if self.kept is None:
                warn(f"note: there is no kept login called {keep} yet; it is kept when this run "
                     "ends, with the cookies of the sites you go to")
            else:
                warn(f"note: using the kept login {keep}")
                # Sites kept earlier stay kept, even if this run does not go to them.
                self.seen_hosts.update(cookie["domain"].lstrip(".").lower()
                                       for cookie in self.kept.get("cookies", []))
        self.apply(self.base)
        self.start_context()

    def at_start_login(self):
        """Is this the login the run started with (not one from a #Switches line)?"""
        return (self.user, self.password) == (self.base_login or (None, None))

    def watch_page(self, page):
        page.on("framenavigated", self.note_frame)

    def note_frame(self, frame):
        if frame.parent_frame is None and self.at_start_login():
            host = host_of(frame.url).lower()
            if host:
                self.seen_hosts.add(host)

    def snapshot_login(self):
        """Copy the cookies of the window now, since the window may be closed before the end."""
        if self.keep and self.at_start_login():
            try:
                self.last_state = self.context.storage_state()
            except PlaywrightError:
                pass

    def keep_login(self):
        """Save the login of the window as the kept login (-k), for the sites it has been to."""
        if not self.keep:
            return
        if self.browser.is_connected():
            self.snapshot_login()
        if self.last_state is None:
            return
        state = state_for_hosts(self.last_state, self.seen_hosts)
        if not state["cookies"]:
            warn(f"note: no cookies to keep, so the kept login {self.keep} was not changed")
            return
        try:
            write_login(self.keep, state)
        except OSError as error:
            warn(f"warning: the login could not be kept: {error.strerror or error}")
            return
        sites = ", ".join(sorted({cookie['domain'].lstrip('.') for cookie in state["cookies"]}))
        warn(f"note: kept the login {self.keep} for {sites}")

    def start_context(self):
        """A fresh browser context, with the current login. Nothing carries over from the last."""
        credentials = None
        if self.user is not None:
            parts = urlsplit(self.home)
            # origin stops the browser from offering the password to any other server.
            credentials = {"username": self.user, "password": self.password,
                           "origin": f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}"}
        self.logged_in = False
        # A kept login is for the run's own login, not for one that a #Switches line brings.
        state = self.kept if self.kept and self.at_start_login() else None
        self.context = self.browser.new_context(
            viewport={"width": self.width, "height": HEIGHT}, http_credentials=credentials,
            storage_state=state)
        self.context.on("page", self.watch_page)
        self.context.new_page()

    def apply(self, options, url=None):
        """Use these settings for the captures that follow. url is the first page that uses them."""
        self.delay = options.delay       # seconds to wait between captures
        self.exclude = options.exclude   # skip pages whose files exist
        self.nolimit = options.nolimit   # see chunk_size()
        self.retry = options.retry       # offer to try again when images did not load
        self.width = options.width       # page width in pixels
        self.pdf, self.text, self.ocr, self.links = (options.pdf, options.text, options.ocr,
                                                    options.links)
        # -t, -c and -e replace the picture, unless -g asks for it as well.
        self.format = options.image or (None if options.pdf or options.text else "jpg")
        self.picture = self.format is not None
        self.output = options.output or self.base_output
        login = options.login or self.base_login
        if login != ((self.user, self.password) if self.user is not None else None):
            # Another user (or none): the login is only offered to the site of its first page.
            self.user, self.password = login or (None, None)
            self.secrets.add(self.password)
            self.home = self.base_home if login == self.base_login else (url or self.home)
            if not self.manual:     # in a window the user logged in to, nothing is changed
                self.context.close()
                self.start_context()

    def current_page(self):
        """The newest open tab."""
        self.context.cookies()      # lets Playwright notice tabs the user opened or closed
        if not self.context.pages:
            raise FatalError("the browser window has been closed")
        return self.context.pages[-1]

    def set_width(self, page):
        if page.viewport_size and page.viewport_size["width"] != self.width:
            page.set_viewport_size({"width": self.width, "height": HEIGHT})

    def open(self, url):
        """Go to url, logging in if the page asks and there are credentials."""
        page = self.current_page()
        self.set_width(page)
        response = goto(page, url)
        if self.manual:
            if response and response.status >= 400:
                warn(f"warning: the server answered HTTP {response.status}")
            return page

        if self.user is not None and related_hosts(host_of(url), host_of(self.home)):
            refused = bool(response) and response.status in (401, 403)
            # Once logged in, a password field on the requested page itself is more likely
            # a settings form than a login, so it must not be submitted.
            sent_away = page.url.split("#")[0].rstrip("/") != url.split("#")[0].rstrip("/")
            if password_fields(page).count() and (not self.logged_in or sent_away or refused):
                try:
                    form_login(page, self.home, self.user, self.password)
                except PlaywrightError as error:
                    raise LoginError(f"login failed: {explain(error)}") from error
                self.logged_in = True
                # Logging in often lands somewhere else, so go back.
                response = goto(page, url)
                if password_fields(page).count() and page.url.rstrip("/") != url.rstrip("/"):
                    raise LoginError("login did not stick: the page asks for it again")
            elif not self.logged_in and response and response.ok:
                if asks_for_password(self.playwright, url):
                    self.logged_in = True
                else:
                    warn("warning: nothing asked for a login; the page is captured as a "
                         "visitor sees it")

        if response and response.status in (401, 403):
            raise CaptureError(refusal(response.status, self.user is not None))
        if response and response.status >= 400:
            warn(f"warning: the server answered HTTP {response.status}")
        return page

    def file_name(self, url):
        room = MAX_PATH - len(os.path.abspath(self.output))
        return image_name(url, max(32, min(MAX_NAME, room)), "." + (self.format or "jpg"))

    def missing_kinds(self, url):
        """What has to be saved for url, as (picture, pdf, text). None means nothing: skip it.

        With -x, a file that exists is not made again, but one that is missing still is.
        """
        wanted = (self.picture, self.pdf, self.text)
        if not self.exclude or "://" not in url:
            return wanted
        stem = self.file_name(url)[:-4]
        extension = "." + (self.format or "jpg")
        part = re.compile(re.escape(stem) + r"(-\d+)?-part\d+" + re.escape(extension),
                          re.IGNORECASE)
        try:
            names = os.listdir(self.output)
        except OSError:
            return wanted
        lower = {each.lower(): each for each in names}
        picture = [each for each in names if part.fullmatch(each)]
        if stem.lower() + extension in lower:
            picture.append(lower[stem.lower() + extension])
        have = (picture, [lower[stem.lower() + ".pdf"]] if stem.lower() + ".pdf" in lower else [],
                [lower[stem.lower() + ".txt"]] if stem.lower() + ".txt" in lower else [])
        existing = [found[0] for found, used in zip(have, wanted) if used and found]
        if not existing:
            return wanted
        need = tuple(used and not found for found, used in zip(have, wanted))
        shown = without_credentials(url)
        if not any(need):
            warn(f"skipping {shown}: {existing[0]} already exists")
            return None
        what = [word for word, missing in zip(((self.format or "jpg").upper(), "PDF", "text file"),
                                              need) if missing]
        warn(f"note: {shown}: {existing[0]} already exists; saving only the {' and the '.join(what)}")
        return need

    def wants_retry(self):
        """With -r: ask whether to load the page again. Without anyone to ask, the answer is no."""
        if not (self.retry and self.can_ask):
            return False
        while True:
            answer = ask("Not all images were loaded during capture. Do you want to retry (y/n)? ")
            if answer is None or answer.lower() in ("n", "no"):
                return False
            if answer.lower() in ("y", "yes"):
                return True

    def pause(self):
        """With -d: wait before every capture but the first."""
        if self.captured_before and self.delay:
            time.sleep(self.delay)
        self.captured_before = True

    def save(self, page, url, kinds=None):
        """Write the page to picture files named after url, and report their names.

        kinds is (picture, pdf, text): what to write. By default, what was asked for.
        """
        if "://" not in url:
            raise CaptureError("there is no web page to capture")
        picture, pdf, text = kinds or (self.picture, self.pdf, self.text)
        name = self.file_name(url)
        fmt = self.format if picture else None
        count, images, incomplete = screenshots(page, self.nolimit, fmt)
        while incomplete and self.wants_retry():
            page.reload(wait_until="load", timeout=LOAD_TIMEOUT)
            settle(page)
            count, images, incomplete = screenshots(page, self.nolimit, fmt)
        if not picture:
            self.save_extras(page, name[:-4], kinds)
            return
        names = part_names(self.output, name, count)
        if count > 1 and not names[0].startswith(name[:-4] + "-part"):
            warn(f"note: parts of {name[:-4]} already exist")
        targets = []
        for each, image in zip(names, images):
            target = write_image(self.output, each, image)
            if os.path.basename(target) != each:
                warn(f"note: {each} already exists")
            print(os.path.normpath(target))
            targets.append(target)
        # One text file and one PDF for the page, even if the JPG came in parts.
        stem = os.path.basename(targets[0])[:-4] if count == 1 else name[:-4]
        self.save_extras(page, stem, kinds)

    def save_extras(self, page, stem, kinds=None):
        """Write the text file and the PDF that were asked for next to the pictures."""
        failed = []
        picture, pdf, text = kinds or (self.picture, self.pdf, self.text)
        if text:
            try:
                self.write_extra(stem + ".txt",
                                 (page_text(page, self.ocr).rstrip() + "\n").encode("utf-8"))
            except (PlaywrightError, OSError) as error:
                failed.append(f"the text file: {explain(error)}")
        if pdf:
            try:
                data = self.manual_pdf(page) if self.manual else page_pdf(page, self.links)
                if data:
                    self.write_extra(stem + ".pdf", data)
                elif not (picture or text):
                    raise CaptureError("no PDF for this site, and nothing else was asked for "
                                       "(use -g j or -g p to save the picture)")
            except (PlaywrightError, OSError, CaptureError) as error:
                failed.append(f"the PDF: {explain(error)}")
        if failed:
            raise CaptureError((f"the {self.format.upper()} was saved, but " if picture else "") + "; ".join(failed))

    def manual_pdf(self, page):
        """A PDF for the -m browser window, which Chromium cannot print from: load the same page
        again in a hidden browser that has the window's cookies (kept in memory only).

        Some sites (a bot check, say) show that browser something else. The first PDF of each
        site is therefore checked against the text in the window. If it differs, no PDFs are made
        for the site, now or in later runs (it is written to NOPDF_FILE), and None is returned.
        """
        host = host_of(page.url).lower()
        if host in self.nopdf:
            if host not in self.pdf_told:
                self.pdf_told.add(host)
                warn(f"note: no PDFs for {host}; a PDF of it once differed from the page in the "
                     f"window. To try again, remove it from {NOPDF_FILE}")
            return None
        hidden = launch_browser(self.playwright, headless=True)
        try:
            context = hidden.new_context(viewport={"width": self.width, "height": HEIGHT},
                                         storage_state=self.context.storage_state())
            copy = context.new_page()
            goto(copy, page.url)
            load_page_fully(copy, MAX_HEIGHT if self.nolimit is None else RUNAWAY_HEIGHT)
            if host not in self.pdf_ok:
                text = "() => document.body ? document.body.innerText : ''"
                overlap = word_overlap(page.evaluate(text), copy.evaluate(text))
                if overlap < PDF_SIMILARITY:
                    self.nopdf.add(host)
                    remember_nopdf(host, overlap)
                    warn(f"warning: the PDF of {host} is not the page in the window (the site "
                         f"may block hidden browsers); it was not saved, and no more PDFs are "
                         f"made for this site. It is noted in {NOPDF_FILE}")
                    return None
                self.pdf_ok.add(host)
            return page_pdf(copy, self.links)
        finally:
            hidden.close()

    def write_extra(self, name, data):
        target = write_image(self.output, name, data)
        if os.path.basename(target) != name:
            warn(f"note: {name} already exists")
        print(os.path.normpath(target))

    def run(self, action, url=None):
        """Do one capture. Report failure and return False, so the rest can go on."""
        try:
            try:
                action()
                return True
            finally:
                self.snapshot_login()
        except (CaptureError, PlaywrightError, OSError) as error:
            if not self.browser.is_connected():
                raise FatalError("the browser has stopped") from error
            self.report(error, url)
            if "crash" in str(error).lower() and not self.manual:
                self.current_page().close()
                self.context.new_page()
            return False

    def report(self, error, url=None):
        message = explain(error)
        if url:
            message = f"{without_credentials(url)}: {message}"
        for secret in self.secrets:
            if secret:      # Playwright's messages can quote the values it typed
                message = message.replace(secret, "***")
        self.problems.append(message)
        warn(message)

    def in_hosts(self, url, hosts):
        host = host_of(url).lower()
        return any(related_hosts(host, other) for other in hosts)

    def browse_site(self, url, kinds=None):
        """The first page of a site (-b): the user gets past a disclaimer or a login by hand.

        What the window shows afterwards is captured, then the requested page if it is another.
        """
        host = host_of(url).lower()
        self.open(url)
        print(f"New site: {host} is open in the window. Do what it asks of you there "
              "(a disclaimer, a login).")
        while True:
            answer = ask("Press Enter to capture, s to skip this site, or q to quit: ")
            if answer is None or answer.lower() == "q":
                self.quit = True
                return
            if answer.lower() == "s":
                self.skipped.append(host)
                print(f"Skipping {host}.")
                return
            if answer == "":
                break
            print("Press Enter, or type s or q.")
        self.sites.append(host)
        page = self.current_page()
        settle(page)
        self.set_width(page)
        shown = page.url
        same = same_page(shown, url)
        shown_kinds = kinds if same else self.missing_kinds(shown)
        if shown_kinds:
            self.save(page, shown, shown_kinds)
        if not same and kinds:
            self.pause()
            self.save(self.open(url), url, kinds)

    def capture(self, url):
        kinds = self.missing_kinds(url)
        if kinds is None:
            return True
        if self.browse and self.in_hosts(url, self.skipped):
            return True
        self.pause()
        if self.browse and not self.in_hosts(url, self.sites):
            return self.run(lambda: self.browse_site(url, kinds), url)
        return self.run(lambda: self.save(self.open(url), url, kinds), url)

    def has_page(self):
        """Is the window showing a page, and not the empty tab it opens with?"""
        return bool(re.match(r"(?i)(https?|file):", self.current_page().url))

    def capture_shown(self):
        if self.browser.is_connected() and not self.has_page():
            warn(NO_PAGE_YET)
            return True
        def action():
            page = self.current_page()
            settle(page)
            self.set_width(page)
            self.sites.append(host_of(page.url).lower())
            kinds = self.missing_kinds(page.url)
            if kinds:
                self.pause()
                self.save(page, page.url, kinds)
        return self.run(action)


def capture_all(session, urls, options=None):
    """Capture urls. options maps a URL to the settings of its place in a list file."""
    good = True
    try:
        for url in urls:
            if session.quit:
                break
            session.apply((options or {}).get(url, session.base), url)
            good &= session.capture(url)
    finally:
        session.apply(session.base)
    return good


def capture_typed(session, text):
    """Capture a URL the user typed at a prompt."""
    try:
        url = check_url(text)
    except ValueError as error:
        warn(f"{text}: {error}")
        return False
    return session.capture(url)


def capture_file(session, path):
    """Capture the pages listed in a file named at a prompt."""
    try:
        lines = read_url_file(path)
    except (OSError, ValueError) as error:
        warn(f"cannot read {path}: {error}")
        return False
    seen = (os.path.normcase(os.path.realpath(path)),)
    pairs, silent, _ = plan_list(lines, session.base, session.problems, session.manual, seen)
    urls, options, good = filter_pairs(pairs, session.problems)
    if not urls:
        warn(f"no usable URL in {path}")
        return False
    good &= capture_all(session, urls, options)
    session.stop = silent       # -s on the list's last #Switches line: do not ask what next
    return good


def menu(session):
    """Ask what to do next, until the user quits. Return False if anything failed."""
    choices = "q = quit, l = load a list, u = capture a URL"
    keys = "q, l or u"
    if session.manual:
        choices += ", p = capture the page shown"
        keys = "q, l, u or p"
    good = True
    while session.browser.is_connected() and not session.stop and not session.quit:
        answer = ask(f"{choices}: ")
        if answer is None or answer.lower() == "q":
            break
        choice = answer.lower()
        if choice == "l":
            path = ask("List file: ")
            if path:    # Windows puts quotes around a file dragged into the window
                good &= capture_file(session, path.strip("\"'"))
        elif choice == "u":
            text = ask("URL: ")
            if text:
                good &= capture_typed(session, text)
        elif choice == "p" and session.manual:
            good &= session.capture_shown()
        elif choice:
            print(f"Type {keys}.")
    return good


def run_session(session, urls, interactive, listed, silent=False, batch=False, options=None):
    """Capture urls, then offer more. listed means a file or several URLs were given.

    batch means the URLs came from a file (-f): nobody is asked about retries for those.
    """
    # Without a terminal there is nobody to ask, unless -i says otherwise.
    more = not silent and (interactive or session.manual or sys.stdin.isatty())
    session.can_ask = more and not batch
    if not session.manual:
        good = capture_all(session, urls, options)
    else:
        if urls:
            session.run(lambda: goto(session.current_page(), urls[0]), urls[0])
            session.sites.append(host_of(urls[0]).lower())     # -b: this one is asked about here
            print("Log in in the browser window.")
        else:       # -m alone: the window opens empty
            session.current_page()
            print("Type an address in the browser window, and log in if you need to.")
        good = True
        # With one URL, capture whatever the user has on screen. With a list, capture the list.
        what = f"the list ({len(urls)} pages)" if listed else "the page shown"
        while True:
            answer = ask(f"Press Enter to capture {what}, l to load a list file, or q to quit: ")
            if answer is None or answer.lower() == "q":
                return True
            if answer == "" and not listed and not session.has_page():
                warn(NO_PAGE_YET)
                continue
            if answer == "":
                good = capture_all(session, urls, options) if listed else session.capture_shown()
                break
            if answer.lower() == "l":
                path = ask("List file: ")
                if path:    # Windows puts quotes around a file dragged into the window
                    session.can_ask = more      # a list typed here is not a batch
                    good = capture_file(session, path.strip("\"'"))
                    break
            else:
                print("Press Enter, or type l or q.")
    if more and not session.quit:
        session.can_ask = True      # what is typed at the menu is not a batch
        good &= menu(session)
    return good


# --- command line ----------------------------------------------------------

def chunk_size(text):
    """The value of -n: 0 for one picture of any height, else the largest height of a chunk."""
    if not text.isdigit() or 0 < int(text) < MIN_CHUNK:
        raise argparse.ArgumentTypeError(f"needs a whole number of pixels, at least {MIN_CHUNK}")
    return int(text)


def seconds(text):
    """The value of -d: a number of seconds, not negative."""
    try:
        value = float(text)
    except ValueError:
        value = -1
    if not 0 <= value < 86400:      # also rejects nan and inf
        raise argparse.ArgumentTypeError("needs a number of seconds, 0 or more")
    return value


def pixels(text):
    """The value of -w: a width in pixels."""
    if not text.isdigit() or not MIN_WIDTH <= int(text) <= MAX_WIDTH:
        raise argparse.ArgumentTypeError(
            f"needs a whole number of pixels, from {MIN_WIDTH} to {MAX_WIDTH}")
    return int(text)


def add_default_chunk(argv):
    """Give -n its 0 where the next word is not a number, so that a URL is not taken for one."""
    result = []
    for position, word in enumerate(argv):
        result.append(word)
        if word == "--nolimit" or re.fullmatch(r"-[hHiIsSmMvVxXrReEtTcClL]*[nN]", word):
            following = argv[position + 1] if position + 1 < len(argv) else ""
            if not re.fullmatch(r"-?\d[\d.,]*(px|k)?", following):
                result.append("0")
    return result


class ImageFormat(argparse.Action):
    """The value of -g: j (JPG) or p (PNG). It must be given."""

    FORMATS = {"j": "jpg", "jpg": "jpg", "p": "png", "png": "png"}

    def __call__(self, parser, namespace, value, option_string=None):
        kind = self.FORMATS.get((value or "").lower())
        if kind is None:
            given = f", not {value!r}" if value else ""
            parser.error(f"{option_string} needs j (JPG) or p (PNG), as in {option_string} j{given}")
        setattr(namespace, self.dest, kind)


def folder_name(text):
    """The answer to the question about -o."""
    text = text.strip("\"'")    # Windows puts quotes around a folder dragged into the window
    if not text or text.startswith("-"):
        raise ValueError("give the name of a folder")
    return text


def image_kind(text):
    if text.lower() not in ImageFormat.FORMATS:
        raise ValueError("answer j or p")
    return text.lower()


# The switches that are asked about when they have no value:
# letter: (long form, what it needs, question, check of the answer)
NEEDS_VALUE = {
    "g": ("--image", "j (JPG) or p (PNG)", "Picture format, j or p: ", image_kind),
    "o": ("--output", "a folder", "Folder for the files: ", folder_name),
    "w": ("--width", "a width in pixels", "Width in pixels: ", pixels),
    "d": ("--delay", "a number of seconds", "Seconds between captures: ", seconds),
}


def bare_switch(word, following):
    """The NEEDS_VALUE letter of word if it is such a switch and has no value, else None."""
    cluster = re.fullmatch(r"-[hHiIsSmMvVxXrReEtTcClLbB]*([gGoOwWdD])", word)
    if cluster:
        letter = cluster.group(1).lower()
    elif len(word) > 2 and word.startswith("--"):      # argparse accepts the start of a long form
        longs = [option for option in build_parser()._option_string_actions if option.startswith(word)]
        letter = next((key for key, value in NEEDS_VALUE.items() if longs == [value[0]]), None)
    else:
        return None
    if letter is None or following is None:
        return letter
    if letter in "wd" and re.fullmatch(r"-?\.?\d[\d.,]*(px|k)?", following):
        return None             # a number, also a negative one: argparse judges it
    if following.startswith("-") or URL_IN_TEXT.match(following):
        return letter
    # An address without a scheme, where a number should be.
    return letter if letter in "wd" and "." in following else None


def ask_values(words, where):
    """words with the missing values put in after -g, -o, -w and -d: the user is asked.

    Nothing is captured until there are answers. Raises FatalError if there is none.
    """
    result = []
    for position, word in enumerate(words):
        result.append(word)
        following = words[position + 1] if position + 1 < len(words) else None
        letter = bare_switch(word, following)
        if letter is None:
            continue
        _, needs, question, check = NEEDS_VALUE[letter]
        warn(f"{where}: {word} needs {needs}")
        while True:
            answer = ask(question)
            if answer is None:
                raise FatalError(f"stopped: {word} needs {needs}")
            try:
                check(answer)
            except (ValueError, argparse.ArgumentTypeError) as error:
                warn(str(error))
                continue
            break
        result.append(folder_name(answer) if letter == "o" else answer)
    return result


class QuietParser(argparse.ArgumentParser):
    """Reports a mistake as a ValueError instead of exiting."""

    def error(self, message):
        raise ValueError(message)


def build_parser(parser_class=argparse.ArgumentParser):
    parser = parser_class(
        prog="pagecap", add_help=False,   # help is added below, to get -H as well
        description="Save whole web pages as JPG (or PNG) files, named after their URLs. "
                    "Existing files are never overwritten.")
    parser.add_argument("-h", "-H", "--help", action="help", help="show this help and exit")
    parser.add_argument("urls", nargs="*", metavar="url",
                        help="pages to capture; https:// is assumed if no scheme is given")
    parser.add_argument("-f", "-F", "--file", help="text file with URLs in it; other text is ignored")
    parser.add_argument("-o", "-O", "--output", default=".", metavar="FOLDER",
                        help="where to put the picture files (default: the current folder)")
    parser.add_argument("-i", "-I", "--interactive", action="store_true",
                        help="ask what to do next even if input is not a terminal")
    parser.add_argument("-n", "-N", "--nolimit", nargs="?", type=chunk_size, metavar="PX",
                        help=f"do not cut pages off at {MAX_HEIGHT} px. Alone: one picture "
                             f"(it may be difficult to open; a JPG holds at most {MAX_JPG_HEIGHT} "
                             "px, so a taller page is saved in parts unless -g p is used). "
                             "With PX: several files, "
                             "each at most PX px high")
    parser.add_argument("-d", "-D", "--delay", type=seconds, default=0, metavar="X",
                        help="wait X seconds between captures (default: 0)")
    parser.add_argument("-w", "-W", "--width", type=pixels, default=WIDTH, metavar="PX",
                        help=f"width of the browser window in pixels (default: {WIDTH})")
    parser.add_argument("-g", "-G", "--image", nargs="?", action=ImageFormat, metavar="j|p",
                        help="the picture format: j for JPG (the default) or p for PNG. With "
                             "-t, -c or -e no picture is saved unless -g is given")
    parser.add_argument("-e", "-E", "--pdf", action="store_true",
                        help="also save a PDF of the page, with its text and links")
    parser.add_argument("-l", "-L", "--nolinks", dest="links", action="store_false",
                        help="leave the links out of the PDF")
    parser.add_argument("-t", "-T", "--text", action="store_true",
                        help="also save the text of the page, as a .txt file")
    parser.add_argument("-c", "-C", "--ocr", action="store_true",
                        help="like --text, and also read the text inside the images "
                             "(uses RapidOCR, offered for installation)")
    parser.add_argument("-x", "-X", "--exclude", action="store_true",
                        help="skip pages whose picture file already exists in the output folder")
    parser.add_argument("-r", "-R", "--retry", action="store_true",
                        help="if some images did not load, ask whether to load the page again "
                             "(not asked for a list given with -f: then the answer is no)")
    parser.add_argument("-s", "-S", "--silent", action="store_true",
                        help="exit after the capture or the list, without asking what next")
    parser.add_argument("-m", "-M", "--manual", action="store_true",
                        help="open a browser window and log in yourself; no URL is needed")
    parser.add_argument("-b", "-B", "--browse", action="store_true",
                        help="like -m, and stop at the first page of each new site, so that "
                             "you can get past a disclaimer or a login in the window")
    parser.add_argument("-u", "-U", "--username", "--user", dest="user", metavar="NAME",
                        help="username, for pages behind a login")
    parser.add_argument("-p", "-P", "--password",
                        help="password; asked for if -u is given without it")
    parser.add_argument("-k", "-K", "--keep-login", type=login_name, metavar="NAME",
                        help="use the login kept under NAME, and keep the login of this run "
                             "under it when the run ends (Windows only; encrypted; with -m you "
                             "log in by hand once)")
    parser.add_argument("-z", "-Z", "--forget-login", type=login_name, metavar="NAME",
                        help="delete the login kept under NAME, and exit")
    parser.add_argument("-v", "-V", "--version", action="version",
                        version=f"%(prog)s {__version__}")
    return parser


def write_error_log(directory, problems):
    """Write the problems of a batch run to a new file in directory. Return its path."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for number in range(1, 1000):
        suffix = "" if number == 1 else f"-{number}"
        target = os.path.join(directory, f"pagecap-errors-{stamp}{suffix}.log")
        try:
            with open(target, "x", encoding="utf-8") as handle:
                handle.write("\n".join(problems) + "\n")
            return target
        except FileExistsError:
            continue
    raise OSError("too many error logs")


def collect_urls(parser, args, problems):
    """Return the usable URLs, the Options of those from a file, whether all of them were
    usable, and whether the file's last #Switches line asked for -s and for -i."""
    texts = list(args.urls)
    lines = []
    if args.file:
        try:
            lines = read_url_file(args.file)
        except (OSError, ValueError) as error:
            parser.error(f"cannot read {args.file}: {error}")
    if not texts and not (args.manual and not args.file) and not [
            line for line in lines if not SWITCHES_LINE.match(line) and urls_in_line(line)]:
        parser.error("give at least one URL, or a file with URLs in it with -f")

    base = options_from(args)
    seen = (os.path.normcase(os.path.realpath(args.file)),) if args.file else ()
    pairs, silent, interactive = plan_list(lines, base, problems, args.manual, seen)
    urls, options, good = filter_pairs([(text, base) for text in texts] + pairs, problems)
    return urls, options, good, silent, interactive


def run(argv=None):
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    argv = ask_values(argv, "command line")
    args = parser.parse_intermixed_args(add_default_chunk(argv))
    if args.password is not None and args.user is None:
        parser.error("-p needs -u")
    if args.silent and args.interactive:
        parser.error("-s cannot be used with -i")
    if args.forget_login:
        if forget_login(args.forget_login):
            print(f"The kept login {args.forget_login} is deleted.")
            return 0
        warn(f"there is no kept login called {args.forget_login}")
        return 1
    if args.browse:
        args.manual = True      # -b needs the window
    if args.manual and args.user is not None:
        parser.error("-m cannot be used with -u: you log in yourself in the window")

    # Find the problems before asking for a password or starting a browser.
    problems = []
    urls, options, good, list_silent, list_interactive = collect_urls(parser, args, problems)
    if not urls and (args.urls or args.file or not args.manual):   # -m alone needs none
        warn("no usable URL")
        return 1
    try:
        prepare_output(args.output)
    except OSError as error:
        warn(f"cannot write to {os.path.abspath(args.output)}: {error.strerror or error}. "
             "Choose another folder with -o")
        return 1
    if args.keep_login and not encrypting():
        # No Windows DPAPI: the cookies would be plain text. The user decides, once, here.
        print("Warning: login cookie information will be stored in plain text on this system "
              f"({login_path(args.keep_login)}).")
        print("  1: continue with unencrypted cookies")
        print("  2: continue without keeping or using login cookies")
        print("  3: abort the run")
        while True:
            answer = ask("Choose 1, 2 or 3: ")
            if answer in (None, "3"):        # no answer (no terminal) also means: do not
                warn("aborted")
                return 1
            if answer == "2":
                args.keep_login = None
                break
            if answer == "1":
                break
            print("Type 1, 2 or 3.")
    if not load_playwright():
        return 1

    password = args.password
    if args.user is not None and password is None:
        try:
            password = getpass.getpass("Password: ")
        except EOFError:
            warn("no password given")
            return 1
    if args.user is not None and urls[0].lower().startswith("http://"):
        warn("warning: http:// sends the password unencrypted")

    session = None
    code = 1
    try:
        with sync_playwright() as playwright:
            session = Session(playwright, urls[0] if urls else "", args.output, args.user, password, args.manual,
                              options_from(args), browse=args.browse, keep=args.keep_login)
            try:
                listed = bool(args.file) or len(urls) > 1
                good &= run_session(session, urls, args.interactive or list_interactive, listed,
                                    args.silent or list_silent, bool(args.file), options)
                code = 0 if good else 1
            finally:
                session.keep_login()
                if session.browser.is_connected():
                    session.browser.close()
    except (FatalError, PlaywrightError) as error:
        if session:
            session.report(error)
        else:
            warn(explain(error))
    finally:
        # Only a batch run (-f) gets an error log, and only if something went wrong.
        problems += session.problems if session else []
        if args.file and problems:
            try:
                warn(f"errors are listed in {write_error_log(args.output, problems)}")
            except OSError as error:
                warn(f"cannot write the error log: {error}")
    return code


def main(argv=None):
    try:
        return run(argv)
    except FatalError as error:     # from reading the switches, before there is a browser
        warn(str(error))
        return 1
    except KeyboardInterrupt:
        warn("stopped")
        return 130


if __name__ == "__main__":
    sys.exit(main())
