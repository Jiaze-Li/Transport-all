"""Offline Zurich MFLI server selection and diagnostics tests. Never open a VISA or LabOne session."""

import unittest
from unittest.mock import Mock, patch

import transport.ppms.controllers.zurich as zurich_ctrl
from transport.ppms.controllers.zurich import (
    NONLOCAL_MFLI_SERVER_CANDIDATES,
    ZurichMFLIController,
)


class ZurichServerSelectionTests(unittest.TestCase):
    def test_server_override_and_shared_default_are_isolated(self):
        with patch.object(zurich_ctrl.socket, "create_connection") as connect:
            connect.return_value.__enter__.return_value = Mock()
            servers, _ = ZurichMFLIController._mfli_reachable_servers(
                candidates=(("192.168.68.250", 8004),)
            )
            self.assertEqual(servers, [("192.168.68.250", 8004)])
            connect.assert_called_once_with(("192.168.68.250", 8004), 1.2)
            connect.reset_mock()
            servers, _ = ZurichMFLIController._mfli_reachable_servers()
            self.assertEqual(servers, list(NONLOCAL_MFLI_SERVER_CANDIDATES))

    def test_unreachable_message_uses_configured_address(self):
        controller = ZurichMFLIController(lambda _: None)
        controller.mfli_server_candidates = (("192.168.68.250", 8004),)
        with patch.object(
            zurich_ctrl.socket, "create_connection", side_effect=TimeoutError("timed out")
        ):
            with self.assertRaises(RuntimeError) as caught:
                controller.connect_mfli("MF-DEV4414")
        message = str(caught.exception)
        self.assertIn("dev4414", message)
        self.assertIn("192.168.68.250", message)
        self.assertNotIn("192.168.69.77", message)
        self.assertNotIn("192.168.69.78", message)


if __name__ == "__main__":
    unittest.main()
