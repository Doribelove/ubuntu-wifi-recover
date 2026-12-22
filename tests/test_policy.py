import unittest
from dataclasses import replace

from wifi_recover.policy import Action, Profile, Recovery, View

AP = Profile("id-a", "Studio", 10, 200, True, True)
DOWN = View("wlp2s0", "down", profiles=(AP,), scan_age=90)
AUTH = replace(DOWN, phase="auth", current=AP.uuid)
ONLINE = replace(AUTH, phase="online")


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.engine = Recovery()
        self.actions = []

    def tick(self, sec, view=DOWN, count=2, enable=True, last=-600):
        result = self.engine.decide(view, sec, count, enable, last)
        if result.kind == "connect":
            self.engine.attempted(sec)
        if result != Action():
            self.actions.append((sec, result.kind))
        return result.kind

    def test_short_outage(self):
        self.tick(0)
        self.tick(10, ONLINE)
        self.tick(90, ONLINE)
        self.assertEqual(self.actions, [])

    def test_ordinary_retry_then_driver_then_profile(self):
        for sec in range(0, 136, 15):
            self.tick(sec)
        self.assertEqual(self.actions, [(45, "connect"), (90, "connect"), (135, "reload")])
        self.engine.reloaded(137)
        self.assertEqual(self.tick(181, last=137), "wait")
        self.assertEqual(self.tick(182, last=137), "connect")

    def test_none_if_online_disabled_or_manual(self):
        for phase in (
            "online",
            "disabled",
            "blocked",
            "unmanaged",
            "not-station",
            "paused",
            "busy",
            "unavailable",
        ):
            for sec in range(0, 800, 15):
                self.tick(sec, replace(DOWN, phase=phase))
        self.assertEqual(self.actions, [])

    def test_auth_prompt_is_not_a_fault(self):
        for sec in range(0, 600, 15):
            self.tick(sec, AUTH, 0)
            self.tick(sec, replace(AUTH, current="different"))
        self.assertEqual(self.actions, [])

    def test_auth_same_profile_can_recover(self):
        for sec in range(0, 150, 15):
            self.tick(sec, AUTH)
        self.assertEqual(self.actions[-1], (135, "reload"))

    def test_no_saved_ap_scans_with_rate_limit(self):
        for sec in range(0, 150, 15):
            self.tick(sec, replace(DOWN, profiles=()))
        self.assertEqual(self.actions, [(45, "scan"), (90, "scan"), (135, "scan")])

    def test_ordinary_retry_backs_off(self):
        for sec in range(0, 230, 15):
            self.tick(sec, enable=False)
        self.assertEqual(self.actions, [(45, "connect"), (90, "connect"), (210, "connect")])

    def test_one_failure_never_reloads(self):
        for sec in range(0, 900, 15):
            self.assertNotEqual(self.tick(sec, count=1), "reload")

    def test_cooldown_survives_restart(self):
        for sec in range(0, 600, 15):
            self.assertNotEqual(self.tick(sec, last=0), "reload")
        # A retry at t=570 still has a 45-second quiet period.
        self.assertEqual(self.tick(600, last=0), "wait")
        self.assertEqual(self.tick(615, last=0), "reload")

    def test_never_reload_before_attempt(self):
        self.tick(0)
        self.assertEqual(self.tick(250), "connect")

    def test_never_take_failures_from_a_different_outage(self):
        self.tick(25, ONLINE)
        self.tick(32)
        self.assertEqual(self.engine.evidence_since(42), 25)
        self.assertEqual(self.engine.evidence_since(600), 300)

    def test_target_change_restarts_attempt_count(self):
        self.tick(0)
        self.tick(45)
        self.tick(90)
        self.assertNotEqual(
            self.tick(135, replace(DOWN, profiles=(replace(AP, uuid="b"),))), "reload"
        )
        self.assertEqual(self.engine.tries, 0)

    def test_only_visible_previously_succeeded_auto_profile(self):
        for variant in ({"visible": False}, {"last_used": 0}, {"automatic": False}):
            profile = replace(AP, **variant)
            self.assertEqual(replace(DOWN, profiles=(profile,)).best(), "")

    def test_priority_then_timestamp(self):
        other = replace(AP, priority=8, last_used=300, uuid="b")
        view = replace(DOWN, profiles=(other, AP))
        self.assertEqual(view.best(), "id-a")
        self.assertEqual(view.best(False), "b")

    def test_stable_recovery_event_only_once(self):
        self.tick(0)
        self.tick(50, ONLINE)
        self.tick(55, ONLINE)
        self.tick(65, ONLINE)
        self.tick(155, ONLINE)
        self.assertEqual(self.actions, [(65, "restored")])

    def test_manual_pause_cancels_recovery_event(self):
        self.tick(0)
        self.tick(60, replace(DOWN, phase="paused"))
        self.tick(90, ONLINE)
        self.tick(110, ONLINE)
        self.assertFalse(self.actions)
