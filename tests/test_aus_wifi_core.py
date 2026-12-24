"""Tests for aus_wifi_core using injected fakes (no browser, no live portal)."""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import requests

from aus_wifi_core import (
    BrowserConfig,
    ConfigError,
    DEFAULT_PORTAL_URL,
    DEFAULT_SSID,
    PortalConfig,
    create_driver,
    get_config,
    get_current_ssid,
    has_internet,
    parse_ssid,
    perform_login,
    portal_is_reachable,
    run_auto_login,
    run_cli,
    LOGIN_NAV_XPATHS,
    USERNAME_XPATH,
    PASSWORD_XPATH,
    SUBMIT_XPATH,
)


def make_config(**overrides) -> PortalConfig:
    values = dict(
        portal_url="http://portal.example.test/",
        ssid="CAMPUS CONNECT AUS",
        username="demo_user",
        password="demo_password",
        browser=BrowserConfig(browser="chromium"),
        timeout=5.0,
        attempts=3,
        retry_delay=0.5,
    )
    values.update(overrides)
    return PortalConfig(**values)


def response(status: int):
    return type("FakeResponse", (), {"status_code": status})()


class SsidAndConfigTests(unittest.TestCase):
    def test_parse_ssid_handles_windows_netsh_output(self):
        output = (
            "\r\n    Name                   : Wi-Fi\r\n"
            "    State                  : connected\r\n"
            "    SSID                   : CAMPUS CONNECT AUS\r\n"
            "    BSSID                  : aa:bb:cc:dd:ee:ff\r\n"
        )
        self.assertEqual(parse_ssid(output), "CAMPUS CONNECT AUS")
        self.assertIsNone(parse_ssid("    State : disconnected\r\n"))

    def test_get_current_ssid_uses_runner_and_decodes_bytes(self):
        def fake_runner(args):
            self.assertEqual(args[0], "netsh")
            return b"    SSID : CAMPUS CONNECT AUS\r\n"

        self.assertEqual(get_current_ssid(fake_runner), "CAMPUS CONNECT AUS")

    def test_get_current_ssid_reports_missing_netsh(self):
        def fake_runner(args):
            raise FileNotFoundError()

        with self.assertRaises(RuntimeError):
            get_current_ssid(fake_runner)

    def test_get_config_requires_credentials(self):
        with self.assertRaises(ConfigError):
            get_config("chromium", env={})
        with self.assertRaises(ConfigError):
            get_config("chromium", env={"aus_wifi_username": "u"})
        with self.assertRaises(ConfigError):
            get_config("chromium", env={"aus_wifi_password": "p"})

    def test_get_config_defaults_and_overrides(self):
        config = get_config(
            "chromium",
            env={"aus_wifi_username": "user1", "aus_wifi_password": "pass1"},
        )
        self.assertEqual(config.portal_url, DEFAULT_PORTAL_URL)
        self.assertEqual(config.ssid, DEFAULT_SSID)
        self.assertEqual(config.attempts, 5)
        self.assertIsNone(config.browser.binary_path)
        self.assertIsNone(config.browser.driver_path)
        self.assertFalse(config.browser.headless)

        fake_path = os.path.abspath(__file__)
        config = get_config(
            "firefox",
            env={
                "AUS_WIFI_USERNAME": "user2",
                "AUS_WIFI_PASSWORD": "pass2",
                "AUS_WIFI_PORTAL_URL": "https://login.example.test/",
                "AUS_WIFI_SSID": "Other WiFi",
                "AUS_WIFI_HEADLESS": "yes",
                "AUS_WIFI_TIMEOUT_SECONDS": "12",
                "AUS_WIFI_ATTEMPTS": "2",
                "AUS_WIFI_RETRY_DELAY": "0.25",
                "FIREFOX_BROWSER_PATH": fake_path,
                "GECKO_DRIVER_PATH": fake_path,
            },
        )
        self.assertEqual(config.portal_url, "https://login.example.test/")
        self.assertEqual(config.ssid, "Other WiFi")
        self.assertTrue(config.browser.headless)
        self.assertEqual(config.timeout, 12.0)
        self.assertEqual(config.attempts, 2)
        self.assertEqual(config.retry_delay, 0.25)
        self.assertEqual(config.browser.binary_path, fake_path)
        self.assertEqual(config.browser.driver_path, fake_path)

    def test_get_config_rejects_bad_inputs(self):
        base = {"aus_wifi_username": "u", "aus_wifi_password": "p"}
        with self.assertRaises(ConfigError):
            get_config("safari", env=base)
        with self.assertRaises(ConfigError):
            get_config("chromium", env={**base, "AUS_WIFI_PORTAL_URL": "ftp://bad"})
        with self.assertRaises(ConfigError):
            get_config("chromium", env={**base, "AUS_WIFI_ATTEMPTS": "0"})
        with self.assertRaises(ConfigError):
            get_config("chromium", env={**base, "AUS_WIFI_TIMEOUT_SECONDS": "abc"})
        with self.assertRaises(ConfigError):
            get_config("chromium", env={**base, "BRAVE_BROWSER_PATH": "/no/such/browser"})
        with self.assertRaises(ConfigError):
            create_driver(BrowserConfig(browser="safari"))


class ConnectivityTests(unittest.TestCase):
    def test_has_internet_requires_204(self):
        self.assertTrue(has_internet(lambda url, timeout, allow_redirects: response(204)))
        self.assertFalse(has_internet(lambda url, timeout, allow_redirects: response(200)))

        def failing_get(url, timeout, allow_redirects):
            raise requests.ConnectionError("offline")

        self.assertFalse(has_internet(failing_get))

    def test_portal_is_reachable_accepts_successful_responses(self):
        self.assertTrue(portal_is_reachable("http://portal.example.test", lambda url, timeout, allow_redirects: response(200)))
        self.assertTrue(portal_is_reachable("http://portal.example.test", lambda url, timeout, allow_redirects: response(302)))
        self.assertFalse(portal_is_reachable("http://portal.example.test", lambda url, timeout, allow_redirects: response(503)))

        def failing_get(url, timeout, allow_redirects):
            raise requests.Timeout("timeout")

        self.assertFalse(portal_is_reachable("http://portal.example.test", failing_get))


class LoginFlowTests(unittest.TestCase):
    def test_run_auto_login_skips_wrong_ssid(self):
        log = []
        result = run_auto_login(
            make_config(),
            ssid_provider=lambda: "Some Other WiFi",
            internet_checker=lambda: self.fail("internet check should not run"),
            portal_checker=lambda url: self.fail("portal check should not run"),
            login_runner=lambda: self.fail("login should not run"),
            sleeper=lambda seconds: self.fail("sleep should not run"),
            log=log.append,
        )
        self.assertEqual(result, "skipped")
        self.assertTrue(any("Skipping" in line for line in log))

    def test_run_auto_login_detects_existing_internet(self):
        result = run_auto_login(
            make_config(),
            ssid_provider=lambda: "CAMPUS CONNECT AUS",
            internet_checker=lambda: True,
            login_runner=lambda: self.fail("login should not run"),
            log=lambda message: None,
        )
        self.assertEqual(result, "already_online")

    def test_run_auto_login_logs_in_when_portal_reachable(self):
        calls = []
        result = run_auto_login(
            make_config(),
            ssid_provider=lambda: "CAMPUS CONNECT AUS",
            internet_checker=lambda: False,
            portal_checker=lambda url: url == "http://portal.example.test/" or self.fail("wrong url"),
            login_runner=lambda: True,
            sleeper=lambda seconds: self.fail("sleep should not run"),
            log=lambda message: None,
        )
        self.assertEqual(result, "logged_in")

    def test_run_auto_login_retries_until_portal_responds(self):
        checks = iter([False, True])
        sleep_calls = []
        result = run_auto_login(
            make_config(attempts=2, retry_delay=1.5),
            ssid_provider=lambda: "CAMPUS CONNECT AUS",
            internet_checker=lambda: False,
            portal_checker=lambda url: next(checks),
            login_runner=lambda: True,
            sleeper=sleep_calls.append,
            log=lambda message: None,
        )
        self.assertEqual(result, "logged_in")
        self.assertEqual(sleep_calls, [1.5])

    def test_run_auto_login_fails_after_attempts_and_logs_in_retries(self):
        sleep_calls = []
        result = run_auto_login(
            make_config(attempts=2, retry_delay=0.1),
            ssid_provider=lambda: "CAMPUS CONNECT AUS",
            internet_checker=lambda: False,
            portal_checker=lambda url: False,
            login_runner=lambda: self.fail("login should not run when portal unreachable"),
            sleeper=sleep_calls.append,
            log=lambda message: None,
        )
        self.assertEqual(result, "failed")
        self.assertEqual(sleep_calls, [0.1])

        login_calls = []
        result = run_auto_login(
            make_config(attempts=2, retry_delay=0.1),
            ssid_provider=lambda: "CAMPUS CONNECT AUS",
            internet_checker=lambda: False,
            portal_checker=lambda url: True,
            login_runner=lambda: login_calls.append(1) or False,
            sleeper=lambda seconds: None,
            log=lambda message: None,
        )
        self.assertEqual(result, "failed")
        self.assertEqual(len(login_calls), 2)

    def test_perform_login_fills_form_without_logging_password(self):
        actions = []

        class FakeElement:
            def __init__(self, name):
                self.name = name

            def click(self):
                actions.append(("click", self.name))

            def clear(self):
                actions.append(("clear", self.name))

            def send_keys(self, value):
                actions.append(("send_keys", self.name, value))

        elements = {
            LOGIN_NAV_XPATHS[0]: FakeElement("nav1"),
            LOGIN_NAV_XPATHS[1]: FakeElement("nav2"),
            USERNAME_XPATH: FakeElement("username"),
            PASSWORD_XPATH: FakeElement("password"),
            SUBMIT_XPATH: FakeElement("submit"),
        }

        class FakeDriver:
            def get(self, url):
                actions.append(("get", url))

        class FakeWait:
            def __init__(self, driver, timeout):
                self.driver = driver
                self.timeout = timeout

            def until(self, locator):
                return elements[locator[1]]

        class FakeBy:
            XPATH = "xpath"

        class FakeEC:
            @staticmethod
            def element_to_be_clickable(locator):
                return locator

        log = []
        success = perform_login(
            FakeDriver(),
            make_config(),
            wait_factory=FakeWait,
            by=FakeBy,
            ec=FakeEC,
            log=log.append,
        )
        self.assertTrue(success)
        self.assertEqual(actions[0], ("get", "http://portal.example.test/"))
        self.assertIn(("click", "nav1"), actions)
        self.assertIn(("click", "nav2"), actions)
        self.assertIn(("send_keys", "username", "demo_user"), actions)
        self.assertIn(("send_keys", "password", "demo_password"), actions)
        self.assertEqual(actions[-1], ("click", "submit"))
        self.assertTrue(all("demo_password" not in line for line in log))

    def test_perform_login_returns_false_on_driver_error(self):
        class BrokenDriver:
            def get(self, url):
                raise RuntimeError("browser failed")

        log = []
        success = perform_login(BrokenDriver(), make_config(), wait_factory=lambda d, t: None, by=object(), ec=object(), log=log.append)
        self.assertFalse(success)
        self.assertTrue(any("browser failed" in line for line in log))

    def test_run_cli_config_error_exit_code(self):
        buffer = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stdout(buffer):
            self.assertEqual(run_cli("chromium"), 2)
        self.assertIn("Configuration error", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
