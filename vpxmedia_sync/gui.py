"""The window (tkinter): the same three steps as the command line.

The sync runs in a worker thread. Everything it says goes to the log
pane; everything it asks (yes/no, login, profile, folders) is shown as a
dialog on the Tk thread while the worker waits for the answer."""

import os
import queue
import sys
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import SPEC, __version__, api, common, profile, sync, tables
from .common import AuthError, Error, NotSentYet

PAD = 8


class GuiUI(common.ConsoleUI):
    """common.UI while the window is open."""

    def __init__(self, app):
        self.app = app

    def interactive(self):
        return True

    def say(self, text=""):
        self.app.post(lambda: self.app.write(str(text)))

    def ask(self, question):
        return self.app.on_main(lambda: messagebox.askyesno(common.CMD, question, parent=self.app.root))

    def prompt(self, text, default=""):
        from tkinter import simpledialog
        return self.app.on_main(lambda: simpledialog.askstring(
            common.CMD, text, initialvalue=default, parent=self.app.root))

    def credentials(self, why=""):
        return self.app.on_main(lambda: LoginDialog(self.app.root, why).result)

    def pick_profile(self, taken, suggestion, why=""):
        return self.app.on_main(lambda: ProfileDialog(self.app.root, taken, suggestion, why).result)

    def pick_folders(self, current, suggestions, why=""):
        return self.app.on_main(lambda: FoldersDialog(self.app.root, current, suggestions, why).result)

    def progress(self, done, total, text=""):
        self.app.post(lambda: self.app.set_progress(done, total, text))


# --- Dialogs ----------------------------------------------------------------

class Dialog(tk.Toplevel):
    """A modal dialog; .result is None when cancelled."""

    def __init__(self, parent, title):
        tk.Toplevel.__init__(self, parent)
        self.withdraw()
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        self.body = ttk.Frame(self, padding=PAD * 2)
        self.body.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())

    def buttons(self, row, ok_text="OK"):
        bar = ttk.Frame(self.body)
        bar.grid(row=row, column=0, columnspan=3, sticky="e", pady=(PAD * 2, 0))
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="right")
        ttk.Button(bar, text=ok_text, command=self.ok, default="active").pack(side="right", padx=(0, PAD))
        self.bind("<Return>", lambda e: self.ok())

    def run(self, focus=None):
        self.update_idletasks()
        parent = self.master
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry("+%d+%d" % (x, y))
        self.deiconify()
        self.grab_set()
        (focus or self).focus_set()
        self.wait_window(self)

    def ok(self):
        self.destroy()

    def cancel(self):
        self.result = None
        self.destroy()


def note(parent, text, row, width=440):
    if text:
        ttk.Label(parent, text=text, wraplength=width, justify="left").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(0, PAD))


class LoginDialog(Dialog):
    def __init__(self, parent, why):
        Dialog.__init__(self, parent, "Log in to vpxmedia")
        note(self.body, why, 0)
        ttk.Label(self.body, text="Username").grid(row=1, column=0, sticky="w")
        self.user = ttk.Entry(self.body, width=32)
        self.user.grid(row=1, column=1, sticky="ew", pady=2)
        ttk.Label(self.body, text="Password").grid(row=2, column=0, sticky="w")
        self.password = ttk.Entry(self.body, width=32, show="•")
        self.password.grid(row=2, column=1, sticky="ew", pady=2)
        note(self.body, "The password is only used to fetch the account's API key; "
                        "it is never saved.", 3)
        self.buttons(4, "Log in")
        self.run(self.user)

    def ok(self):
        self.result = (self.user.get().strip(), self.password.get())
        self.destroy()


class ProfileDialog(Dialog):
    def __init__(self, parent, taken, suggestion, why):
        Dialog.__init__(self, parent, "Cabinet profile")
        text = (why + "\n\n" if why else "") + (
            "Each cabinet syncs under its own profile, a short name such as basement, so one "
            "account can sync several cabinets. Two cabinets must not share one.")
        if taken:
            text += ("\n\nThis account's profiles are in the list. Pick one only if it's this "
                     "same cabinet (for example, reinstalled); otherwise type a new name.")
        note(self.body, text, 0)
        ttk.Label(self.body, text="Profile").grid(row=1, column=0, sticky="w", padx=(0, PAD))
        self.name = ttk.Combobox(self.body, values=list(taken), width=32)
        self.name.set(suggestion or "")
        self.name.grid(row=1, column=1, sticky="ew")
        self.buttons(2)
        self.run(self.name)

    def ok(self):
        self.result = self.name.get().strip()
        self.destroy()


class FoldersDialog(Dialog):
    def __init__(self, parent, current, suggestions, why):
        Dialog.__init__(self, parent, "Tables folders")
        self.resizable(True, True)
        note(self.body, (why + "\n\n" if why else "") + (
            "The folders that hold your tables. Each table is a folder of its own (with its "
            ".vpx and its medias folder) somewhere inside them."), 0, 520)
        self.list = tk.Listbox(self.body, height=6, width=64, activestyle="none")
        self.list.grid(row=1, column=0, columnspan=2, sticky="nsew")
        for f in current or suggestions[:1]:
            self.list.insert("end", f)
        side = ttk.Frame(self.body)
        side.grid(row=1, column=2, sticky="n", padx=(PAD, 0))
        ttk.Button(side, text="Add…", command=self.add).pack(fill="x")
        ttk.Button(side, text="Remove", command=self.remove).pack(fill="x", pady=(4, 0))
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(1, weight=1)
        self.buttons(2)
        self.run()

    def add(self):
        start = self.list.get("end") if self.list.size() else os.path.expanduser("~")
        folder = filedialog.askdirectory(parent=self, initialdir=start, mustexist=True,
                                         title="Choose a tables folder")
        if folder:
            folder = os.path.normpath(folder)
            if folder not in self.list.get(0, "end"):
                self.list.insert("end", folder)

    def remove(self):
        for i in reversed(self.list.curselection()):
            self.list.delete(i)

    def ok(self):
        self.result = list(self.list.get(0, "end"))
        if not self.result:
            messagebox.showinfo(common.CMD, "Add at least one folder.", parent=self)
            return
        self.destroy()


# --- The window -------------------------------------------------------------

class App:
    def __init__(self, root):
        self.root = root
        self.inbox = queue.Queue()
        self.busy = False
        self.review_url = ""
        root.title("vpxmedia sync")
        root.minsize(640, 480)
        root.geometry("780x600")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        common.set_ui(GuiUI(self))
        self.root.after(50, self.pump)
        self.refresh()
        self.write("vpxmedia sync %s (sync API spec %s), %s" % (__version__, SPEC, api.BASE))
        self.write("1. Send the table list.  2. Pick media on the review page and click "
                   "\"Send to cabinet\".  3. Download.")

    # -- layout --

    def build(self):
        outer = ttk.Frame(self.root, padding=PAD * 2)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        cab = ttk.LabelFrame(outer, text="This cabinet", padding=PAD)
        cab.grid(row=0, column=0, sticky="ew")
        cab.columnconfigure(1, weight=1)
        self.account = tk.StringVar()
        self.profile = tk.StringVar()
        self.folders = tk.StringVar()
        rows = (("Account", self.account), ("Profile", self.profile), ("Tables folders", self.folders))
        for r, (label, var) in enumerate(rows):
            ttk.Label(cab, text=label).grid(row=r, column=0, sticky="nw", padx=(0, PAD), pady=2)
            ttk.Label(cab, textvariable=var, wraplength=520, justify="left").grid(
                row=r, column=1, sticky="w", pady=2)
        self.login_btn = ttk.Button(cab, text="Log in…", command=self.login_or_out)
        self.login_btn.grid(row=0, column=2, sticky="e")
        self.profile_btn = ttk.Button(cab, text="Change…", command=self.change_profile)
        self.profile_btn.grid(row=1, column=2, sticky="e")
        self.folders_btn = ttk.Button(cab, text="Change…", command=self.change_folders)
        self.folders_btn.grid(row=2, column=2, sticky="e")

        steps = ttk.LabelFrame(outer, text="Sync", padding=PAD)
        steps.grid(row=1, column=0, sticky="ew", pady=(PAD, 0))
        steps.columnconfigure(2, weight=1)
        self.send_btn = ttk.Button(steps, text="Send table list", width=20, command=self.send)
        self.review_btn = ttk.Button(steps, text="Open review page", width=20, command=self.open_review)
        self.download_btn = ttk.Button(steps, text="Download media", width=20, command=self.download)
        texts = ("Scans the tables and sends their names and media file names (no files).",
                 "Pick the media on the website, then click \"Send to cabinet\" there.",
                 "Downloads what you picked; files it replaces are backed up.")
        for r, (btn, text) in enumerate(zip((self.send_btn, self.review_btn, self.download_btn), texts)):
            ttk.Label(steps, text="%d" % (r + 1), font=("TkDefaultFont", 12, "bold")).grid(
                row=r, column=0, padx=(0, PAD))
            btn.grid(row=r, column=1, sticky="w", pady=2)
            ttk.Label(steps, text=text, wraplength=420, justify="left").grid(
                row=r, column=2, sticky="w", padx=(PAD, 0))
        extra = ttk.Frame(steps)
        extra.grid(row=3, column=1, columnspan=2, sticky="w", pady=(PAD, 0))
        self.preview_btn = ttk.Button(extra, text="Preview download", command=self.preview)
        self.preview_btn.pack(side="left")
        self.undo_btn = ttk.Button(extra, text="Undo last download", command=self.undo)
        self.undo_btn.pack(side="left", padx=(PAD, 0))

        status = ttk.Frame(outer)
        status.grid(row=2, column=0, sticky="ew", pady=(PAD, 0))
        status.columnconfigure(1, weight=1)
        self.status = tk.StringVar(value="Ready.")
        ttk.Label(status, textvariable=self.status).grid(row=0, column=0, sticky="w")
        self.bar = ttk.Progressbar(status, mode="determinate")
        self.bar.grid(row=0, column=1, sticky="ew", padx=(PAD, 0))

        self.log = ScrolledText(outer, height=12, wrap="word", state="disabled",
                                font=("TkFixedFont", 10), relief="flat", borderwidth=1)
        self.log.grid(row=3, column=0, sticky="nsew", pady=(PAD, 0))

        self.buttons = [self.login_btn, self.profile_btn, self.folders_btn, self.send_btn,
                        self.review_btn, self.download_btn, self.preview_btn, self.undo_btn]

    # -- threads --

    def post(self, fn):
        """Runs fn on the Tk thread, without waiting."""
        self.inbox.put((fn, None))

    def on_main(self, fn):
        """Runs fn on the Tk thread and returns its result (the worker waits)."""
        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {}
        done = threading.Event()
        self.inbox.put((lambda: box.__setitem__("v", fn()), done))
        done.wait()
        return box.get("v")

    def pump(self):
        try:
            while True:
                fn, done = self.inbox.get_nowait()
                try:
                    fn()
                except Exception:
                    self.write(traceback.format_exc())
                finally:
                    if done:
                        done.set()
        except queue.Empty:
            pass
        self.root.after(50, self.pump)

    def work(self, label, fn, then=None):
        """Runs fn in a worker; errors go to the log and a dialog."""
        if self.busy:
            return
        self.busy = True
        self.set_buttons()
        self.status.set(label + "…")
        self.bar.configure(mode="indeterminate")
        self.bar.start(12)
        self.write("")
        self.write("— %s —" % label)

        def run():
            result, error = None, None
            try:
                result = fn()
            except Error as e:
                common.log("%s: %s" % (label, e))
                error = e
            except Exception as e:
                error = e
                self.post(lambda: self.write(traceback.format_exc()))
            self.post(lambda: self.done(label, result, error, then))

        threading.Thread(target=run, daemon=True).start()

    def done(self, label, result, error, then):
        self.busy = False
        self.bar.stop()
        self.bar.configure(mode="determinate", value=0)
        if error is None:
            self.status.set("%s: done." % label)
            if then:
                then(result)
        elif isinstance(error, NotSentYet):
            self.status.set("Waiting for the review page.")
            self.write(str(error))
            if error.review_url and messagebox.askyesno(
                    common.CMD, "Nothing has been sent to this cabinet yet.\n\nPick the media on the "
                    "review page and click \"Send to cabinet\", then download again.\n\n"
                    "Open the review page now?", parent=self.root):
                common.open_browser(error.review_url)
        else:
            self.status.set("%s: stopped." % label)
            self.write(str(error))
            if not (isinstance(error, Error) and str(error) == "Download cancelled."):
                messagebox.showerror(common.CMD, str(error), parent=self.root)
        self.refresh()

    # -- display --

    def write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def set_progress(self, done, total, text):
        if total <= 0:
            return
        if str(self.bar.cget("mode")) != "determinate":
            self.bar.stop()
            self.bar.configure(mode="determinate")
        self.bar.configure(maximum=total, value=done)
        self.status.set("%s %d/%d" % (text, done, total))

    def set_buttons(self):
        for b in self.buttons:
            b.state(["disabled"] if self.busy else ["!disabled"])
        if not self.busy:
            if not self.review_url:
                self.review_btn.state(["disabled"])
            if not sync.undoable():
                self.undo_btn.state(["disabled"])

    def refresh(self):
        state = common.load_state()
        self.profile.set(state.get("profile") or "not set yet (asked at the first send)")
        folders, source = tables.configured_folders(state)
        if folders:
            text = "\n".join(f + ("" if os.path.isdir(f) else "  (not found)") for f in folders)
            if source not in ("settings", "--tables"):
                text += "\n(from VPX's settings)"
        else:
            text = "not set yet (asked at the first send)"
        self.folders.set(text)
        newest = sorted(state["scans"].values(), key=lambda s: s.get("created", 0))
        self.review_url = (newest[-1].get("review_url") or "") if newest else ""
        has_key = bool(common.read_key())
        self.login_btn.configure(text="Log out" if has_key else "Log in…")
        if not has_key:
            self.account.set("not logged in")
        elif not self.account.get() or self.account.get() == "not logged in":
            self.account.set("logged in (checking…)")
            threading.Thread(target=self.check_account, daemon=True).start()
        self.set_buttons()

    def check_account(self):
        try:
            _, me = api.request("GET", api.API + "/me", key=common.read_key(), tries=1)
            text = "%s on %s" % (me.get("user") or "?", api.BASE)
        except AuthError:
            text = "the saved key no longer works: log in again"
        except Error:
            text = "logged in (vpxmedia can't be reached right now)"
        self.post(lambda: self.account.set(text))

    # -- actions --

    def login_or_out(self):
        if common.read_key():
            if messagebox.askyesno(common.CMD, "Forget this account's API key here?", parent=self.root):
                common.forget_key()
                self.account.set("")
                self.write("Logged out.")
                self.refresh()
            return
        self.account.set("")
        self.work("Log in", api.login)

    def change_profile(self):
        def fn():
            profile.choose(api.Client(), common.load_state())
        self.work("Change profile", fn)

    def change_folders(self):
        state = common.load_state()
        current, _ = tables.configured_folders(state)
        answer = FoldersDialog(self.root, current, [], "").result
        if answer is None:
            return
        missing = [f for f in answer if not os.path.isdir(f)]
        if missing:
            messagebox.showerror(common.CMD, "Not found: %s" % ", ".join(missing), parent=self.root)
            return
        tables.set_folders(state, [os.path.abspath(f) for f in answer])
        self.refresh()

    def send(self):
        def then(url):
            self.review_url = url
            if url:
                self.write("Opening the review page in the browser…")
                common.open_browser(url)
        self.work("Send table list", lambda: sync.send(), then)

    def open_review(self):
        if self.review_url:
            common.open_browser(self.review_url)

    def download(self):
        self.work("Download media", lambda: sync.download())

    def preview(self):
        self.work("Preview download", lambda: sync.download(dry_run=True))

    def undo(self):
        if not messagebox.askyesno(common.CMD, "Take the last download back? The files it put in "
                                   "are removed and the backed-up files put back.", parent=self.root):
            return
        self.work("Undo last download", lambda: sync.undo())

    def close(self):
        if self.busy and not messagebox.askyesno(
                common.CMD, "Still working. Quit anyway? A download that's cut off is finished "
                "the next time you download.", parent=self.root):
            return
        self.root.destroy()


def dpi_aware():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            pass


def main():
    dpi_aware()
    try:
        root = tk.Tk()
    except tk.TclError as e:
        print("%s: can't open a window (%s). Run %s --help for the command line." % (
            common.CMD, e, common.CMD), file=sys.stderr)
        return 2
    if sys.platform.startswith("linux"):
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
    App(root)
    root.mainloop()
    return 0
