"""Choosing a folder or a file to save opens the system's own dialog (user,
2026-12-12: the program's own Tk windows felt foreign on Windows).

No window is opened: a stand-in root records what the program asks of Tk.
"""
import tkinter.filedialog as tk_filedialog
import tkinter.messagebox as tk_messagebox
import unittest

from transport.ppms.ui import dialogs


class _FakeTk:
    def __init__(self, system):
        self.system = system
        self.calls = []
        self.scripts = []

    def call(self, *args):
        self.calls.append(args)
        if args == ("tk", "windowingsystem"):
            return self.system
        return ""

    def eval(self, script):
        self.scripts.append(script)
        return ""


class _FakeRoot:
    def __init__(self, system):
        self.tk = _FakeTk(system)


class NativeFolderDialogTests(unittest.TestCase):
    def setUp(self):
        for name in ("_show", "_english_native_show"):
            if hasattr(tk_messagebox, name):
                self.addCleanup(setattr, tk_messagebox, name, getattr(tk_messagebox, name))
        self.addCleanup(setattr, dialogs, "_NATIVE_MESSAGE_SHOW", dialogs._NATIVE_MESSAGE_SHOW)

    def test_askdirectory_is_left_to_the_system(self):
        before = tk_filedialog.askdirectory
        for system in ("win32", "aqua", "x11"):
            with self.subTest(system=system):
                self.assertTrue(dialogs.use_english_tk_dialogs(_FakeRoot(system)))
                self.assertIs(tk_filedialog.askdirectory, before)
                self.assertIs(dialogs.filedialog.askdirectory, before)

    def test_tk_choosers_do_not_replace_the_native_dialogs(self):
        root = _FakeRoot("win32")
        dialogs.use_english_tk_dialogs(root)
        script = "\n".join(root.tk.scripts)
        self.assertIn("::tk_messageBox", script)
        self.assertNotIn("tk_chooseDirectory", script)
        self.assertNotIn("chooseDir", script)
        for command in ("tk_getSaveFile", "tk_getOpenFile", "tkfbox"):
            self.assertNotIn(command, script)

    def test_save_and_open_dialogs_are_left_to_the_system(self):
        before = (tk_filedialog.asksaveasfilename, tk_filedialog.askopenfilename)
        dialogs.use_english_tk_dialogs(_FakeRoot("win32"))
        self.assertEqual((tk_filedialog.asksaveasfilename, tk_filedialog.askopenfilename), before)

    def test_the_programs_own_folder_window_is_gone(self):
        for name in ("EditableFolderDialog", "editable_folder_dialog", "_NATIVE_ASK_DIRECTORY"):
            self.assertFalse(hasattr(dialogs, name), name)


if __name__ == "__main__":
    unittest.main()
