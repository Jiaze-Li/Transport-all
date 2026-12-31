"""When a lock-in's range steps down, and that it never takes turns with
the step up for ever (user, 2026-11-16: "pls make sure the auto-range
function work well and not get stuck in an endless auto-ranging loop").

The PPMS SR830 rule (user, 2026-12-12): after two points in a row it steps
straight down to the smallest range that keeps R at or under 20 % of full
scale; every change of range or time constant waits max(20 s, 20 tau).  The
Zurich's rule is still 1 % (LOCKIN_DOWNRANGE_FRACTION).  The loops it could
run into, and what stops each:

- an SR830 whose finer range overloads on the input while R stays small (a
  harmonic beside the fundamental): down, overload, up, down ... an overload
  holds a floor for ten points, and after two failed step-downs in a row
  the floor holds until a new set-up, pass or sweep;
- the Zurich, whose firmware chooses the range: a "low" autorange that
  keeps the range was asked for again every few readings for good.

Here: the PPMS SR830 rule (PPMSScanRunner._autorange_sr830) and the
Zurich's, each against a stand-in instrument.  More of the PPMS rule is in
test_ppms_current_callbacks, test_ppms_run_save_zero and test_ppms_sr830_tc.
"""
import time
import inspect
import unittest
from unittest import mock

import transport.ppms.controllers.sr830 as sr830_ctrl
import transport.ppms.controllers.zurich as zurich_ctrl
import transport.ppms.engine.runner as runner_mod

SCALES = sr830_ctrl.NONLOCAL_SR830_FULL_SCALE_V


class SR830:
    """An SR830's range, as the rule sees it.  ``overloads_below``: every
    range finer than this SENS index overloads the input, whatever R is."""

    def __init__(self, index, overloads_below=0):
        self.index, self.overloads_below, self.writes = index, overloads_below, []
        self.harmonic, self.r_v, self.latched = 1, 0.0, []

    def write(self, command):
        self.writes.append(command)
        if command.startswith("SENS "):
            self.index = int(command.split()[1])
        if command.startswith("HARM "):
            self.harmonic = int(command.split()[1])

    def query(self, command):
        if command == "LIAS?":
            # What latched since the last read, then the condition now.
            return str(self.latched.pop(0) if self.latched else self.status())
        return {"SENS?": str(self.index), "*ESR?": "0", "HARM?": str(self.harmonic),
                "SNAP? 1,2,3,4,9": f"0,0,{self.r_v!r},0,17.0"}[command]

    def status(self, locked=True):
        return (1 if self.index < self.overloads_below else 0) | (0 if locked else 8)


class Rule(unittest.TestCase):
    """One SR830 range rule, driven reading by reading: step(r_v, status)
    returns the action text ("" when the range is kept)."""

    def setUp(self):
        patcher = mock.patch.object(time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_readings(self, device, step, fraction, readings, locked=True, volts=None):
        """``readings`` readings of a signal at ``fraction`` of the range in
        use (or a fixed ``volts``); the actions, in order."""
        actions = []
        for _ in range(readings):
            r_v = volts if volts is not None else fraction * SCALES[device.index]
            actions.append(step(r_v, device.status(locked)))
        return actions


class PpmsSR830RuleTests(Rule):
    """The PPMS SR830 rule (PPMSScanRunner._autorange_sr830), reading by
    reading against the stand-in (each reading here stands for one point):
    down after two points to the 20 % range, up on an overload, and a floor
    so it never loops."""

    def make(self, index, overloads_below=0):
        import threading
        import types
        from transport.ppms.state import PPMSAppState
        device = SR830(index, overloads_below)
        state = PPMSAppState.__new__(PPMSAppState)
        state.sr830_range_states = {}
        state.zurich_controller = None
        state.ppms_instrument_controllers = {"830_a": types.SimpleNamespace(
            instrument=device, lock=threading.RLock(), label="SR830-1", connected=True)}
        self.runner = runner = runner_mod.PPMSScanRunner(state, post_ui=lambda callback: callback())
        runner.query_numbers = lambda key, command, n: (
            (float(device.index),) if command == "SENS?" else (10.0,))
        actions = []

        class Sink:
            def on_sr830_range(self, key, label, status, action, index):
                actions.append(action)

        sink = Sink()

        def step(r_v, status, allow_down=True):
            actions.clear()
            runner._autorange_sr830("830_a", r_v, status, allow_down=allow_down, sink=sink)
            return actions[-1]

        return device, step

    def new_set_up(self):
        self.runner.clear_sr830_range_floor()

    def test_the_rule_is_twenty_percent_after_two_points(self):
        self.assertEqual(runner_mod.PPMS_SR830_DOWNRANGE_FRACTION, 0.20)
        self.assertEqual(runner_mod.PPMS_SR830_DOWNRANGE_READINGS, 2)
        self.assertEqual(runner_mod.PPMS_SR830_DOWNRANGE_MAX_STEPS, 6)
        self.assertEqual(runner_mod.PPMS_SR830_FLOOR_POINTS, 10)
        self.assertEqual(runner_mod.PPMS_SR830_FAILED_DOWNRANGES_TO_STOP, 2)
        self.assertEqual(sr830_ctrl.LOCKIN_DOWNRANGE_FRACTION, 0.01)   # the Zurich's rule
        self.assertEqual(sr830_ctrl.LOCKIN_UPRANGE_FRACTION, 0.85)     # the Zurich's step-up rule

    def test_the_wait_after_a_change_is_20_s_or_20_tau(self):
        settle = runner_mod.sr830_change_settle_s
        self.assertEqual((runner_mod.PPMS_SR830_CHANGE_SETTLE_MIN_S,
                          runner_mod.PPMS_SR830_CHANGE_SETTLE_TAUS), (20.0, 20.0))
        self.assertEqual(settle(8), 20.0)        # 100 ms
        self.assertEqual(settle(10), 20.0)       # 1 s
        self.assertEqual(settle(11), 60.0)       # 3 s
        self.assertEqual(settle(12), 200.0)      # 10 s

    def test_a_signal_the_next_range_would_hold_above_20_percent_keeps_the_range(self):
        for fraction in (0.12, 0.14, 0.5, 0.98):
            with self.subTest(fraction=fraction):
                device, step = self.make(17)
                self.assertEqual(self.run_readings(device, step, fraction, 30), [""] * 30)
                self.assertEqual(device.index, 17)

    def test_two_points_jump_straight_to_the_20_percent_range(self):
        device, step = self.make(17)                      # 1 mV full scale
        volts = 9e-6                                       # 0.9 % of 1 mV
        actions = self.run_readings(device, step, None, 12, volts=volts)
        # 50 uV (SENS 13) is the smallest range that keeps 9 uV at or under 20 %.
        self.assertEqual(actions[:2], ["", "SENS 17->13 (low signal)"])
        self.assertEqual(actions[2:], [""] * 10)           # 18 % of 50 uV: it stays
        self.assertEqual(device.index, 13)

    def test_a_much_smaller_signal_jumps_once_and_stops(self):
        device, step = self.make(17)
        volts = 3e-6                                       # 0.3 % of 1 mV
        actions = [a for a in self.run_readings(device, step, None, 60, volts=volts) if a]
        self.assertEqual(actions, ["SENS 17->12 (low signal)"])     # 20 uV: 15 %
        self.assertEqual(self.run_readings(device, step, None, 60, volts=volts), [""] * 60)

    def test_an_unlocked_reference_never_steps_down(self):
        device, step = self.make(17)
        self.assertEqual(self.run_readings(device, step, 1e-4, 40, locked=False), [""] * 40)
        self.assertEqual(device.index, 17)

    def test_an_overload_steps_up_at_once(self):
        device, step = self.make(10, overloads_below=12)
        self.assertEqual(step(0.1 * SCALES[10], device.status()), "SENS 10->11 (overload)")
        self.assertEqual(step(0.1 * SCALES[11], device.status()), "SENS 11->12 (overload)")
        self.assertEqual(step(0.1 * SCALES[12], device.status()), "")

    def test_two_failed_step_downs_hold_the_floor_for_the_run(self):
        """The endless loop: every range finer than 100 uV overloads on the
        input (the fundamental) while R (a harmonic) is tiny on all of them.
        One failure holds the floor for ten points; the retry goes no lower
        than the range that failed; a second failure in a row holds it."""
        device, step = self.make(16, overloads_below=14)   # 500 uV; finer than 100 uV overloads
        volts = 20e-9
        actions = [a for a in self.run_readings(device, step, None, 400, volts=volts) if a]
        climb = ["SENS 10->11 (overload)", "SENS 11->12 (overload)",
                 "SENS 12->13 (overload)", "SENS 13->14 (overload)"]
        self.assertEqual(actions, ["SENS 16->10 (low signal)", *climb,
                                   "SENS 14->10 (low signal)", *climb])
        self.assertEqual(device.index, 14)
        self.assertEqual(self.run_readings(device, step, None, 400, volts=volts), [""] * 400)

    def test_one_failure_waits_ten_points_before_the_retry(self):
        device, step = self.make(14, overloads_below=14)
        volts = 20e-9
        first = self.run_readings(device, step, None, 2, volts=volts)
        self.assertEqual(first, ["", "SENS 14->8 (low signal)"])
        ups = self.run_readings(device, step, None, 6, volts=volts)
        self.assertEqual(ups, [f"SENS {i}->{i + 1} (overload)" for i in range(8, 14)])
        # The overload that reached 14 holds it for ten points ...
        self.assertEqual(self.run_readings(device, step, None, 10, volts=volts), [""] * 10)
        # ... then two points ask again, and the retry goes no lower than 8.
        self.assertEqual(self.run_readings(device, step, None, 2, volts=volts),
                         ["", "SENS 14->8 (low signal)"])

    def test_a_step_down_that_holds_forgets_the_failure(self):
        device, step = self.make(14, overloads_below=14)
        volts = 20e-9
        self.run_readings(device, step, None, 8, volts=volts)        # one failure, back at 14
        self.assertEqual(device.index, 14)
        device.overloads_below = 0                                    # the input calms down
        # Ten points held, two that ask (14 -> 8), and the first reading after the wait.
        self.run_readings(device, step, None, 13, volts=volts)
        self.assertEqual(device.index, 8)
        state = self.runner.state.sr830_range_states["830_a"]
        self.assertEqual((state.failed_downranges, state.failed_range), (0, None))

    def test_a_new_set_up_forgets_the_floor(self):
        device, step = self.make(14, overloads_below=14)
        self.run_readings(device, step, None, 60, volts=20e-9)   # two failed tries, back at 14
        self.assertEqual(device.index, 14)
        self.assertTrue(self.runner.state.sr830_range_states["830_a"].floor_for_run)
        device.overloads_below = 0
        self.assertEqual(self.run_readings(device, step, None, 30, volts=20e-9), [""] * 30)
        self.new_set_up()
        self.assertEqual([a for a in self.run_readings(device, step, None, 2, volts=20e-9) if a],
                         ["SENS 14->8 (low signal)"])

    def test_a_range_changed_by_hand_waits_and_forgets_the_floor(self):
        """User, 2026-12-12: a range changed on the front panel waits like
        any other change, and the range chosen there is the new start."""
        device, step = self.make(14, overloads_below=14)
        self.run_readings(device, step, None, 60, volts=20e-9)   # floor held for the run
        device.index, device.overloads_below = 20, 0              # turned by hand
        writes = len(device.writes)
        self.assertEqual(self.runner._autorange_sr830("830_a", 20e-9, 0), 20.0)
        self.assertEqual(len(device.writes), writes, "the program wrote nothing")
        state = self.runner.state.sr830_range_states["830_a"]
        self.assertFalse(state.floor_for_run)
        self.assertIsNone(state.overload_floor)
        self.assertTrue(state.clear_latch_pending)
        # After the wait it judges afresh: two points, then down from 20.
        self.assertEqual([a for a in self.run_readings(device, step, None, 2, volts=20e-9) if a],
                         ["SENS 20->14 (low signal)"])

    def test_a_time_constant_changed_by_hand_waits_too(self):
        device, step = self.make(14)
        codes = {"OFLT": 10}
        self.runner.query_numbers = lambda key, command, n: (
            (float(device.index),) if command == "SENS?" else (float(codes["OFLT"]),))
        self.assertEqual(step(0.5 * SCALES[14], 0), "")
        codes["OFLT"] = 11                                        # 3 s, on the front panel
        self.assertEqual(self.runner._autorange_sr830("830_a", 0.5 * SCALES[14], 0), 60.0)
        self.assertEqual(self.runner._autorange_sr830("830_a", 0.5 * SCALES[14], 0), 0.0)
        self.assertEqual(device.writes, [])

    def test_a_later_reading_of_a_point_only_steps_up(self):
        device, step = self.make(17, overloads_below=18)
        for _ in range(10):
            self.assertEqual(step(1e-9, 0, False), "")
        self.assertEqual(step(1e-9, device.status(), False), "SENS 17->18 (overload)")

    def test_no_pattern_of_overloads_makes_more_than_a_few_changes(self):
        """Whatever range overloads and however small R is, the number of
        range changes in a long run is bounded: the codes passed once, plus
        two failed step-downs (a jump of at most six codes and the climb
        back) before the floor holds for the run."""
        for start in (2, 9, 17, 26):
            for overloads_below in (0, 5, 12, 20, 26):
                for volts in (1e-10, 3e-8, 4e-6, 2e-3):
                    with self.subTest(start=start, overloads_below=overloads_below, volts=volts):
                        device, step = self.make(start, overloads_below=overloads_below)
                        actions = [a for a in self.run_readings(device, step, None, 600, volts=volts) if a]
                        bound = 27 + runner_mod.PPMS_SR830_FAILED_DOWNRANGES_TO_STOP * (
                            1 + runner_mod.PPMS_SR830_DOWNRANGE_MAX_STEPS)
                        self.assertLessEqual(len(actions), bound)
                        self.assertEqual(self.run_readings(device, step, None, 300, volts=volts), [""] * 300,
                                         "settled: no change in the next 300 readings")


class Firmware:
    """The Zurich's own autorange: ``ranges`` are the ranges it chooses, one
    per call (the last one for every later call)."""

    def __init__(self, *ranges):
        self.ranges, self.calls, self.range = list(ranges), 0, None

    def choose(self):
        return self.ranges[min(self.calls, len(self.ranges) - 1)]

    def request(self, command):
        assert command == "autorange", command
        old = self.range
        self.range = self.choose()
        self.calls += 1
        return {"autorange": {"old_input_range_v": old, "input_range_v": self.range}}


class PeakFirmware(Firmware):
    """A firmware that takes the smallest range of twice the input peak."""

    RANGES = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0)

    def __init__(self, start):
        super().__init__(start)
        self.range, self.peak_v = start, 0.0

    def choose(self):
        return next((r for r in self.RANGES if r >= 2 * self.peak_v), self.RANGES[-1])


class ZurichTests(unittest.TestCase):
    def make(self, start, *chosen, firmware=None):
        from transport.ppms.controllers.zurich import ZurichMFLIController
        controller = ZurichMFLIController(lambda _text: None)
        firmware = firmware or Firmware(*chosen)
        firmware.range = start
        controller.mfli_bridge = firmware
        controller.mfli_config = {"input_range_v": start}
        return controller, firmware

    @staticmethod
    def read(controller, utilization, readings):
        return [controller._auto_range_mfli({"input_utilization": utilization}) for _ in range(readings)]

    @staticmethod
    def follow(controller, firmware, peak_v, readings):
        """``readings`` readings of an input of ``peak_v`` on whatever range
        the firmware has chosen; the actions."""
        firmware.peak_v = peak_v
        return [a for a in (controller._auto_range_mfli({"input_utilization": peak_v / firmware.range})
                            for _ in range(readings)) if a]

    def test_an_input_above_one_percent_keeps_the_range(self):
        for utilization in (0.012, 0.05, 0.14, 0.5):
            with self.subTest(utilization=utilization):
                controller, firmware = self.make(0.1, 0.01)
                self.assertEqual(self.read(controller, utilization, 40), [""] * 40)
                self.assertEqual(firmware.calls, 0)

    def test_a_low_autorange_that_keeps_the_range_is_not_asked_for_again(self):
        """The endless loop: a weak signal on the lowest range.  The firmware
        keeps 1 mV; it was asked again after every six readings, for good."""
        controller, firmware = self.make(0.001, 0.001)
        actions = self.read(controller, 0.002, 500)
        self.assertEqual([a for a in actions if a], ["RANGE 0.001->0.001 V (low)"])
        self.assertEqual(actions.index("RANGE 0.001->0.001 V (low)"), 2, "after three low readings")
        self.assertEqual(firmware.calls, 1)
        self.assertEqual(controller.mfli_low_floor_v, 0.001)

    def test_it_steps_down_while_the_firmware_lowers_the_range(self):
        controller, firmware = self.make(0.1, 0.01, 0.001, 0.001)
        actions = [a for a in self.read(controller, 0.002, 500) if a]
        self.assertEqual(actions, ["RANGE 0.1->0.01 V (low)", "RANGE 0.01->0.001 V (low)",
                                   "RANGE 0.001->0.001 V (low)"])
        self.assertEqual(firmware.calls, 3)

    def test_a_signal_that_grows_and_shrinks_is_still_followed(self):
        """Review, 2026-11-16: one step up after a step down blocked every
        later step down, so 20 uV stayed on the 30 mV range for the rest of
        the scan."""
        controller, firmware = self.make(1.0, firmware=PeakFirmware(1.0))
        self.assertEqual(self.follow(controller, firmware, 5e-3, 10), ["RANGE 1->0.01 V (low)"])
        self.assertEqual(self.follow(controller, firmware, 9e-3, 10), ["RANGE 0.01->0.03 V (overload/high)"])
        self.assertEqual(controller.mfli_low_readings_needed, 6, "twice as many low readings next time")
        actions = self.follow(controller, firmware, 20e-6, 2000)
        # After six low readings in a row, down to the lowest range (2 % of it).
        self.assertEqual(actions, ["RANGE 0.03->0.001 V (low)"])
        self.assertEqual(firmware.range, 0.001)

    def test_two_ranges_that_take_turns_do_so_ever_more_rarely(self):
        """A finer range that is too fine, a coarser one that reads low: each
        turn needs twice as many low readings as the one before."""
        controller, firmware = self.make(0.1)
        firmware.ranges = [0.01, 0.1] * 50
        changes, readings = [], 0
        while readings < 5000:
            utilization = 0.95 if firmware.range == 0.01 else 0.002
            if controller._auto_range_mfli({"input_utilization": utilization}):
                changes.append(readings)
            readings += 1
        downs = [index for index, _ in enumerate(changes) if index % 2 == 0]
        self.assertLessEqual(len(changes), 22, "about 2 x log2(5000 / 3)")
        self.assertGreater(len(downs), 3, "and it is still tried")
        gaps = [later - earlier for earlier, later in zip(changes[0::2], changes[2::2])]
        self.assertEqual(gaps, sorted(gaps), "each turn later than the one before")
        self.assertGreaterEqual(gaps[-1], 4 * gaps[0])
        # The released rule: a change every three or four readings, for good.
        self.assertLessEqual(controller.mfli_low_readings_needed, zurich_ctrl.MFLI_DOWNRANGE_READINGS_LIMIT)

    def test_an_overload_is_still_answered_on_a_range_the_firmware_kept(self):
        controller, firmware = self.make(0.001, 0.001, 0.01, 0.01)
        self.read(controller, 0.002, 10)
        self.assertEqual(controller.mfli_low_floor_v, 0.001)
        self.assertEqual(controller._auto_range_mfli({"input_utilization": 0.9}),
                         "RANGE 0.001->0.01 V (overload/high)")
        self.assertEqual(controller._run_mfli_autorange("input overload"), "RANGE 0.01->0.01 V (input overload)")
        # Above the range it kept, a step down may be asked for again.
        self.assertEqual([a for a in self.read(controller, 0.002, 10) if a], ["RANGE 0.01->0.01 V (low)"])
        self.assertEqual(controller.mfli_low_floor_v, 0.01)

    def test_a_step_up_alone_changes_nothing(self):
        # Never stepped down: a signal that grew and shrank is followed.
        controller, firmware = self.make(0.01, 0.1, 0.01, 0.01)
        self.assertEqual(controller._auto_range_mfli({"input_utilization": 0.9}),
                         "RANGE 0.01->0.1 V (overload/high)")
        self.assertEqual(controller.mfli_low_readings_needed, 3)
        self.assertEqual([a for a in self.read(controller, 0.002, 500) if a],
                         ["RANGE 0.1->0.01 V (low)", "RANGE 0.01->0.01 V (low)"])

    def test_the_point_reads_of_stfmr_ppms_and_shv_come_through_the_same_guard(self):
        """read_stfmr_mfli, as the ST-FMR, PPMS and SHHV pages read the
        Zurich, with the real autorange behind it."""
        controller, firmware = self.make(0.1, 0.01, 0.1, 0.1)
        sample = {"input_overload": False, "input_extrema_valid": True, "input_utilization": 0.002}
        with mock.patch.object(controller, "read_mfli", side_effect=lambda _hz: dict(sample)):
            actions = [controller.read_stfmr_mfli(17.0, auto_range=True).get("auto_range", "") for _ in range(3)]
            self.assertEqual(actions, ["", "", "RANGE 0.1->0.01 V (low)"])
            sample.update(input_overload=True, input_utilization=1.0)
            self.assertEqual(controller.read_stfmr_mfli(17.0, auto_range=True)["auto_range"],
                             "RANGE 0.01->0.1 V (STFMR input overload)")
            self.assertEqual(controller.mfli_low_readings_needed, 6)
            sample.update(input_overload=False, input_utilization=0.002)
            actions = [controller.read_stfmr_mfli(17.0, auto_range=True).get("auto_range", "") for _ in range(12)]
            # The cool-down's three, then six low readings in a row.
            self.assertEqual([i for i, a in enumerate(actions) if a], [8])
            # A set-up's own autorange starts afresh.
            controller.read_stfmr_mfli(17.0, auto_range=True, initial=True)
            self.assertEqual((controller.mfli_low_readings_needed, controller.mfli_low_floor_v), (3, 0.0))

    def test_a_new_set_up_starts_afresh(self):
        from transport.ppms.controllers.zurich import ZurichMFLIController
        for reason in ZurichMFLIController.MFLI_RANGE_FRESH_REASONS:
            with self.subTest(reason=reason):
                controller, firmware = self.make(0.001, 0.001)
                self.read(controller, 0.002, 10)
                controller.mfli_low_readings_needed, controller.mfli_stepped_down = 48, True
                controller._run_mfli_autorange(reason)
                self.assertEqual((controller.mfli_low_floor_v, controller.mfli_low_readings_needed,
                                  controller.mfli_stepped_down), (0.0, 3, False))
        self.assertEqual(ZurichMFLIController.MFLI_RANGE_FRESH_REASONS, ("initial", "STFMR frequency start"))
        import inspect
        self.assertIn("self.forget_mfli_range_guard()", inspect.getsource(ZurichMFLIController.configure_mfli))

    def test_ppms_and_shv_forget_it_where_they_forget_the_sr830_floors(self):
        """Review, 2026-11-16: a new excitation, pass or sweep forgot the
        SR830 floors and left the Zurich held back."""
        from transport.ppms.engine.runner import PPMSScanRunner
        from transport.ppms.state import PPMSAppState
        state = PPMSAppState()
        state.sr830_range_states = {}
        state.zurich_controller = mock.Mock()
        runner = PPMSScanRunner(state, post_ui=lambda _cb: None)
        runner.clear_sr830_range_floor()                                   # a pass's or sweep's first point
        runner.clear_sr830_range_floor(("830_a",), zurich=True)            # a new excitation
        self.assertEqual(state.zurich_controller.forget_mfli_range_guard.call_count, 2)
        runner.clear_sr830_range_floor(("830_a",))                         # one SR830 alone
        self.assertEqual(state.zurich_controller.forget_mfli_range_guard.call_count, 2)
        state.zurich_controller = None                                    # a page without a Zurich
        runner.clear_sr830_range_floor()
        import inspect
        self.assertIn("clear_sr830_range_floor(active_lockins, zurich=True)",
                      inspect.getsource(PPMSScanRunner.configure_transport_scan))

    def test_the_tick_off_reads_only(self):
        controller, firmware = self.make(0.001, 0.001)
        controller.mfli_auto_range_enabled = False
        self.assertEqual(self.read(controller, 0.0001, 20), [""] * 20)
        self.assertEqual(firmware.calls, 0)


if __name__ == "__main__":
    unittest.main()
