"""Connect all on the Connections page: the PPMS, every instrument and the
Zurich that are not connected yet, and nothing while a scan runs.

Window-free: no Tk window, no instrument."""
import sys
import types
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent))
from transport.ppms.state import PPMSAppState
from transport.ppms.ui.panel import PPMSPanelView

DEVICES = ("6221", "2400", "830_a", "830_b")


class ConnectAllTests(unittest.TestCase):

    def page(self, connected=(), scan_running=False, environment_busy=False, zurich_busy=False):
        calls = []
        controllers = {
            key: types.SimpleNamespace(connected=key in connected) for key in DEVICES
        }
        page = types.SimpleNamespace(
            state=types.SimpleNamespace(
                scan_running=scan_running,
                environment_busy=environment_busy,
                zurich_busy=zurich_busy,
                ppms_environment_controller=types.SimpleNamespace(connected="ppms" in connected),
                ppms_instrument_controllers=controllers,
                zurich_controller=types.SimpleNamespace(mfli_connected="zurich" in connected),
            ),
            _ppms_sr830_keys=lambda: ("830_a", "830_b"),
            connect_ppms_environment=lambda: calls.append("ppms"),
            connect_ppms_device=calls.append,
            connect_ppms2_zurich=lambda: calls.append("zurich"),
        )
        PPMSPanelView.connect_all_ppms_instruments(page)
        return calls

    def test_everything_not_connected_yet_is_connected(self):
        self.assertEqual(self.page(), ["ppms", *DEVICES, "zurich"])
        self.assertEqual(self.page(connected=("ppms", "6221", "zurich")), ["2400", "830_a", "830_b"])
        self.assertEqual(self.page(connected=("ppms", *DEVICES, "zurich")), [])

    def test_what_is_busy_is_left_alone(self):
        self.assertEqual(self.page(environment_busy=True, zurich_busy=True), list(DEVICES))
        self.assertEqual(self.page(scan_running=True), [], "nothing during a scan")

    def test_the_real_state_has_what_the_page_reads(self):
        state = PPMSAppState(lambda _message: None)
        for name in ("scan_running", "environment_busy", "zurich_busy",
                     "ppms_environment_controller", "ppms_instrument_controllers", "zurich_controller"):
            self.assertTrue(hasattr(state, name), name)
        self.assertFalse(state.ppms_environment_controller.connected)


if __name__ == "__main__":
    unittest.main()
