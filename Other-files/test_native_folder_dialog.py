"""The program uses the system's own dialogs: folder choice, Save as and
message boxes (user, 2026-12-12: the program's own Tk windows felt foreign on
Windows, and the lab PC runs Windows in English, so nothing forces English).

No window is opened: the checks look at what the program installs over
tkinter, and at the source of the start-up path.
"""
import inspect
import tkinter.filedialog as tk_filedialog
import tkinter.messagebox as tk_messagebox
import unittest

from transport.ppms import app_shell
from transport.ppms.ui import dialogs


class NativeDialogTests(unittest.TestCase):
    def test_tkinter_dialog_functions_are_the_standard_ones(self):
        for module, name in ((tk_filedialog, "askdirectory"),
                             (tk_filedialog, "asksaveasfilename"),
                             (tk_filedialog, "askopenfilename"),
                             (tk_messagebox, "_show")):
            with self.subTest(name=name):
                self.assertEqual(getattr(module, name).__module__, module.__name__)
        self.assertIs(dialogs.filedialog, tk_filedialog)
        self.assertIs(dialogs.messagebox, tk_messagebox)

    def test_the_programs_own_dialogs_are_gone(self):
        for name in ("EditableFolderDialog", "editable_folder_dialog", "_NATIVE_ASK_DIRECTORY",
                     "english_message_box", "_NATIVE_MESSAGE_SHOW", "_ENGLISH_TK_DIALOGS",
                     "use_english_tk_dialogs"):
            self.assertFalse(hasattr(dialogs, name), name)

    def test_start_up_does_not_replace_tks_dialogs(self):
        source = inspect.getsource(app_shell)
        for text in ("use_english_tk_dialogs", "tk_chooseDirectory", "tk_getSaveFile",
                     "tk_messageBox", "mclocale"):
            self.assertNotIn(text, source)


if __name__ == "__main__":
    unittest.main()
