#!/usr/bin/env python3
"""linkcap: save every link you copy to the clipboard in a text file.

Start it, then copy links as usual (Ctrl+C on a link or an address bar).
Each link is appended to linkcap.txt at once, one per line, ready to be
used as a list file for pagecap (-f). Stop with Ctrl+C.
"""

import argparse
import os
import re
import sys
import time

__version__ = "1.3.0"

DEFAULT_FILE = "linkcap.txt"
POLL_SECONDS = 0.4
LINK = re.compile(r"https?://\S+", re.IGNORECASE)


def warn(message):
    print(message, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- clipboard

class WindowsClipboard:
    """Reads the clipboard text through the Windows API (no extra packages)."""

    CF_UNICODETEXT = 13

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
        kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        self.user32, self.kernel32 = user32, kernel32

    def sequence(self):
        """A number that changes each time something is copied."""
        return self.user32.GetClipboardSequenceNumber()

    def text(self):
        """The clipboard text, or None (nothing there, or it is busy)."""
        for _ in range(5):  # another program may hold the clipboard briefly
            if self.user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return None
        try:
            if not self.user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                return None
            handle = self.user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            pointer = self.kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return self.ctypes.wstring_at(pointer)
            finally:
                self.kernel32.GlobalUnlock(handle)
        finally:
            self.user32.CloseClipboard()


class TkClipboard:
    """Fallback for other systems: tkinter, which comes with Python."""

    def __init__(self):
        import tkinter

        self.tk = tkinter
        self.root = tkinter.Tk()
        self.root.withdraw()

    def sequence(self):
        return None  # no change counter, so the text itself is compared

    def text(self):
        try:
            return self.root.clipboard_get()
        except self.tk.TclError:
            return None  # empty, or not text


def open_clipboard():
    try:
        if sys.platform == "win32":
            return WindowsClipboard()
        return TkClipboard()
    except (ImportError, OSError, AttributeError) as error:
        sys.exit(f"error: cannot read the clipboard on this system ({error})")
    except Exception as error:  # tkinter without a display raises TclError
        sys.exit(f"error: cannot read the clipboard on this system ({error})")


# -------------------------------------------------------------------- links

def trim_link(link):
    """Drop punctuation that ends a sentence or closes a bracket around a link."""
    pairs = {")": "(", "]": "[", "}": "{", ">": "<"}
    while link:
        last = link[-1]
        if last in ".,;:!?'\"*":
            link = link[:-1]
        elif last in pairs and link.count(last) > link.count(pairs[last]):
            link = link[:-1]  # "(see https://x.com/a)" but keep ".../Foo_(bar)"
        else:
            break
    return link


def find_links(text, detect=False):
    """The links in clipboard text.

    Normally text counts only when every non-empty line is a single link, so
    a copied paragraph that happens to mention an address is left alone. With
    detect, every link found anywhere in the text is returned.
    """
    if detect:
        found = (trim_link(match) for match in LINK.findall(text))
        return [link for link in found if LINK.fullmatch(link)]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not all(LINK.fullmatch(line) for line in lines):
        return []
    return lines


def clipboard_entries(text, detect=False, everything=False):
    """What to save for one copy: links, or with everything, the text itself.

    Text that is only links is saved as links in either case. Other text is
    saved whole with everything (-a); with detect as well, the links found in
    it follow, one per line.
    """
    links = find_links(text)
    if links or not everything:
        return find_links(text, detect)
    body = "\n".join(line.rstrip() for line in text.strip().splitlines())
    if not body:
        return []
    if detect:
        found = find_links(text, True)
        if found:
            body += "\n" + "\n".join(found)
    return [body]


def label(entry):
    """A short form of an entry for messages."""
    first, *rest = entry.split("\n")
    if len(first) > 70:
        first = first[:67] + "..."
    return first + (f" (+{len(rest)} more lines)" if rest else "")


class LinkFile:
    """Appends links to the file; a link that cannot be written is kept and
    tried again at the next change, so a locked file loses nothing."""

    def __init__(self, path):
        self.path = path
        self.pending = []
        self.failing = False
        self.count = 0

    def remove(self):
        """Delete an existing file (-o). Returns an error text or None."""
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        except OSError as error:
            return f"cannot remove {self.path}: {error.strerror or error}"
        return None

    def check(self):
        """Make sure the file can be written before anything is captured."""
        folder = os.path.dirname(os.path.abspath(self.path))
        if not os.path.isdir(folder):
            return f"the folder {folder} does not exist"
        if os.path.isdir(self.path):
            return f"{self.path} is a folder, not a file"
        existed = os.path.exists(self.path)
        try:
            with open(self.path, "a", encoding="utf-8"):
                pass
        except OSError as error:
            return f"cannot write to {self.path}: {error.strerror or error}"
        if not existed:
            try:
                os.remove(self.path)  # leave nothing behind until a link comes
            except OSError:
                pass
        return None

    def add(self, links):
        self.pending.extend(links)
        self.flush()

    def flush(self):
        if not self.pending:
            return
        try:
            with open(self.path, "ab+") as handle:
                prefix = b""
                if handle.tell() > 0:  # keep the old content on its own lines
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) not in (b"\n", b"\r"):
                        prefix = b"\n"
                data = "".join(link + "\n" for link in self.pending)
                handle.write(prefix + data.encode("utf-8"))
        except OSError as error:
            if not self.failing:
                warn(f"warning: cannot write to {self.path} "
                     f"({error.strerror or error}); keeping {len(self.pending)} "
                     "link(s) and trying again")
            self.failing = True
            return
        if self.failing:
            print(f"writing to {self.path} works again", flush=True)
        self.failing = False
        for link in self.pending:
            print(f"saved: {label(link)}", flush=True)
        self.count += len(self.pending)
        self.pending = []


# --------------------------------------------------------------------- main

def build_parser():
    parser = argparse.ArgumentParser(
        prog="linkcap",
        add_help=False,
        description="Save links copied to the clipboard in a text file, one "
                    "per line. Stop with Ctrl+C.",
        epilog="Switches work in upper and lower case and can be combined, "
               "e.g. -od, -fFILE, --file=FILE, --OVERWRITE.")
    parser.add_argument("-h", "-H", "--help", action="help",
                        help="show this help and exit")
    parser.add_argument("-f", "-F", "--file", default=DEFAULT_FILE, metavar="FILE",
                        help=f"file to append links to (default {DEFAULT_FILE})")
    parser.add_argument("-o", "-O", "--overwrite", action="store_true",
                        help="remove the file first if it exists, "
                             "instead of adding to it")
    parser.add_argument("-d", "-D", "--detect", action="store_true",
                        help="also find links inside copied text, "
                             "not only when the text is a link")
    parser.add_argument("-a", "-A", "--all", action="store_true",
                        help="save all copied text, not only links. With -d, the links "
                             "found in the text are repeated on lines of their own "
                             "(not when the text is only links)")
    parser.add_argument("-v", "-V", "--version", action="version",
                        version=f"linkcap {__version__}")
    return parser


def run(args):
    target = LinkFile(args.file)
    if args.overwrite:
        problem = target.remove()
        if problem:
            sys.exit(f"error: {problem}")
    problem = target.check()
    if problem:
        sys.exit(f"error: {problem}")

    clipboard = open_clipboard()
    seen = set()
    last_sequence = clipboard.sequence()
    last_text = clipboard.text()  # what was copied before we started is ignored
    print(f"linkcap {__version__}: copy links to save them in "
          f"{os.path.abspath(args.file)} (Ctrl+C to stop)", flush=True)

    try:
        while True:
            time.sleep(POLL_SECONDS)
            sequence = clipboard.sequence()
            if sequence is not None and sequence == last_sequence:
                target.flush()  # retry anything that could not be written
                continue
            text = clipboard.text()
            if text is None:
                target.flush()
                continue  # busy or not text; look again next time
            if sequence is None and text == last_text:
                target.flush()
                continue
            last_sequence, last_text = sequence, text
            fresh = []
            for link in clipboard_entries(text, args.detect, args.all):
                if link in seen:
                    print(f"already saved: {label(link)}", flush=True)
                else:
                    seen.add(link)
                    fresh.append(link)
            target.add(fresh)
            if not fresh:
                target.flush()
    except KeyboardInterrupt:
        pass

    if target.pending:
        target.flush()
    if target.pending:
        warn(f"warning: {len(target.pending)} link(s) could not be saved:")
        for link in target.pending:
            warn(f"  {label(link)}")
    print(f"\n{target.count} link(s) saved in {args.file}")
    return 1 if target.pending else 0


def lower_long_switches(argv):
    """Let --Detect and --FILE=x work: lower-case long switch names only."""
    result = []
    for position, arg in enumerate(argv):
        if arg == "--":
            result.extend(argv[position:])
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            arg = name.lower() + equals + value
        result.append(arg)
    return result


def main():
    return run(build_parser().parse_args(lower_long_switches(sys.argv[1:])))


if __name__ == "__main__":
    sys.exit(main())
