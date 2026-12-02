"""An SR830's front panel shows X and Y once the program has connected it
(user, 2026-11-15: "when the SR830 connect, it should display X and Y in its
font panel instead of R and theta").  The program had set R and theta
("DDEF 1,1,0" / "DDEF 2,1,0").

Here: the commands, and the PPMS SR830 slots' Connect.  The checked
set-up that follows at once (display commands included) is in
test_ppms_sr830_tc.
"""
import inspect
import unittest
from unittest import mock

from transport.ppms.controllers.sr830 import SR830_DISPLAY_XY_COMMANDS
from transport.ppms.controllers.visa import SafeVisaIdentityController
from transport.ppms.state import PPMSAppState

SR830 = "Stanford_Research_Systems,SR830,s/n12345,ver1.07"
SHOW_XY = [("write", "DDEF 1,0,0"), ("write", "DDEF 2,0,0")]


class Session:
    """A VISA session that keeps what it is sent, in order."""

    def __init__(self, identity=SR830, refuse=""):
        self.identity, self.refuse, self.log, self.closed = identity, refuse, [], False

    def query(self, command):
        self.log.append(("query", command))
        return self.identity

    def write(self, command):
        self.log.append(("write", command))
        if self.refuse and command.startswith(self.refuse):
            raise RuntimeError("VI_ERROR_TMO")

    def clear(self):
        pass

    def close(self):
        self.closed = True


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.logged = []

    def visa(self, session):
        import transport.ppms.controllers.visa as visa_ctrl
        import transport.ppms.controllers.zurich as zurich_ctrl
        manager = mock.Mock()
        manager.open_resource.return_value = session
        for patcher in (mock.patch.object(visa_ctrl, "pyvisa", object()),
                        mock.patch.object(visa_ctrl, "acquire_shared_visa_manager", return_value=manager),
                        mock.patch.object(visa_ctrl, "release_shared_visa_manager"),
                        mock.patch.object(visa_ctrl, "acquire_instrument_lease"),
                        mock.patch.object(zurich_ctrl, "acquire_instrument_lease"),
                        mock.patch.object(visa_ctrl, "release_instrument_lease"),
                        mock.patch.object(zurich_ctrl, "release_instrument_lease"),
                        mock.patch.object(visa_ctrl.time, "sleep"),
                        mock.patch.object(zurich_ctrl.time, "sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_commands_are_x_on_ch1_and_y_on_ch2_without_a_ratio(self):
        # DDEF i, j, k: CH1 j = 0 X (1 R); CH2 j = 0 Y (1 theta); k = 0 no ratio.
        self.assertEqual(SR830_DISPLAY_XY_COMMANDS, ("DDEF 1,0,0", "DDEF 2,0,0"))

    def test_no_page_sets_r_and_theta_any_more(self):
        import transport.ppms.app as app
        import transport.ppms.controllers.sr830 as sr830_ctrl
        import transport.ppms.controllers.zurich as zurich_ctrl
        import transport.ppms.engine.runner as runner_mod
        import transport.ppms.ui.panel as panel_mod
        source = "\n".join(inspect.getsource(m) for m in (app, sr830_ctrl, zurich_ctrl, runner_mod, panel_mod))
        code = [line.split("#")[0] for line in source.splitlines()]
        self.assertEqual([line.strip() for line in code if "DDEF 1,1" in line or "DDEF 2,1" in line], [])
        # sr830: the definition and __all__; panel: the import and the set-up loop.
        self.assertEqual(sum("SR830_DISPLAY_XY_COMMANDS" in line for line in code), 4)

    def test_ppms_sr830_connect_only_asks_the_identity(self):
        """Connect writes nothing; the panel's checked set-up follows at once."""
        for key in ("830_a", "830_b", "830_c"):
            with self.subTest(key=key):
                session = Session()
                self.visa(session)
                controller = PPMSAppState(self.logged.append).ppms_instrument_controllers[key]
                self.assertIs(type(controller), SafeVisaIdentityController)
                self.assertEqual(controller.connect("GPIB0::8::INSTR"), SR830)
                self.assertEqual(session.log, [("query", "*IDN?")])

    def test_a_device_that_is_not_an_sr830_is_sent_nothing(self):
        session = Session("KEITHLEY INSTRUMENTS INC.,MODEL 2400")
        self.visa(session)
        controller = PPMSAppState(self.logged.append).ppms_instrument_controllers["830_a"]
        with self.assertRaisesRegex(RuntimeError, "is not SR830-1"):
            controller.connect("GPIB0::8::INSTR")
        self.assertEqual(session.log, [("query", "*IDN?")])
        self.assertTrue(session.closed)


if __name__ == "__main__":
    unittest.main()
