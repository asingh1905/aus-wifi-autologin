"""Shared logic for the AUS campus Wi-Fi auto-login scripts.

The module keeps configuration validation, SSID parsing, connectivity checks,
Selenium login automation and retry orchestration independent of the two thin
launcher scripts so the behavior can be tested without opening a browser.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence
from urllib.parse import urlparse

import requests

DEFAULT_PORTAL_URL = "http://122.252.242.93/"
DEFAULT_SSID = "CAMPUS CONNECT AUS"
INTERNET_CHECK_URL = "https://www.google.com/generate_204"

LOGIN_NAV_XPATHS: tuple[str, ...] = (
    "/html/body/div/div[3]/a[1]",
    "/html/body/div/div[3]/a[2]",
)
USERNAME_XPATH = '//*[@id="form1"]/div[1]/input[1]'
PASSWORD_XPATH = '//*[@id="form1"]/div[1]/input[2]'
SUBMIT_XPATH = '//*[@id="form1"]/div[3]/input'


class ConfigError(ValueError):
    """Raised when required environment variables are missing or invalid."""


@dataclass(frozen=True)
class BrowserConfig:
    browser: str
    binary_path: Optional[str] = None
    driver_path: Optional[str] = None
    headless: bool = False


@dataclass(frozen=True)
class PortalConfig:
    portal_url: str
    ssid: str
    username: str
    password: str
    browser: BrowserConfig
    timeout: float = 10.0
    attempts: int = 5
    retry_delay: float = 2.0


def _clean_env(env: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = env.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _optional_existing_path(env: Mapping[str, str], name: str, label: str) -> Optional[str]:
    value = _clean_env(env, name)
    if not value:
        return None
    if not os.path.exists(value):
        raise ConfigError(f"{label} path does not exist: {value}")
    return value


def get_config(browser: str, env: Mapping[str, str] | None = None) -> PortalConfig:
    if browser not in ("chromium", "firefox"):
        raise ConfigError(f"Unsupported browser variant: {browser}")
    source = os.environ if env is None else env

    username = _clean_env(source, "aus_wifi_username", "AUS_WIFI_USERNAME")
    password = _clean_env(source, "aus_wifi_password", "AUS_WIFI_PASSWORD")
    if not username or not password:
        raise ConfigError(
            "Set aus_wifi_username and aus_wifi_password environment variables "
            "(do not hardcode credentials in the scripts)."
        )

    portal_url = _clean_env(source, "AUS_WIFI_PORTAL_URL") or DEFAULT_PORTAL_URL
    parsed = urlparse(portal_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError("AUS_WIFI_PORTAL_URL must be a valid http:// or https:// URL.")

    ssid = _clean_env(source, "AUS_WIFI_SSID") or DEFAULT_SSID
    headless = _clean_env(source, "AUS_WIFI_HEADLESS").lower() in ("1", "true", "yes", "on")

    try:
        timeout = float(_clean_env(source, "AUS_WIFI_TIMEOUT_SECONDS") or "10")
        attempts = int(_clean_env(source, "AUS_WIFI_ATTEMPTS") or "5")
        retry_delay = float(_clean_env(source, "AUS_WIFI_RETRY_DELAY") or "2")
    except ValueError as exc:
        raise ConfigError("AUS_WIFI_TIMEOUT_SECONDS, AUS_WIFI_ATTEMPTS and AUS_WIFI_RETRY_DELAY must be numbers.") from exc
    if timeout <= 0 or retry_delay < 0 or not 1 <= attempts <= 20:
        raise ConfigError("Use a positive timeout, non-negative retry delay and 1-20 attempts.")

    if browser == "chromium":
        binary_path = _optional_existing_path(source, "BRAVE_BROWSER_PATH", "Brave/Chrome browser")
        driver_path = _optional_existing_path(source, "CHROME_DRIVER_PATH", "ChromeDriver")
    else:
        binary_path = _optional_existing_path(source, "FIREFOX_BROWSER_PATH", "Firefox browser")
        driver_path = _optional_existing_path(source, "GECKO_DRIVER_PATH", "GeckoDriver")

    return PortalConfig(
        portal_url=portal_url,
        ssid=ssid,
        username=username,
        password=password,
        browser=BrowserConfig(browser=browser, binary_path=binary_path, driver_path=driver_path, headless=headless),
        timeout=timeout,
        attempts=attempts,
        retry_delay=retry_delay,
    )


def parse_ssid(netsh_output: str) -> Optional[str]:
    match = re.search(r"(?m)^\s*SSID\s*:\s*(.+?)\s*$", str(netsh_output or ""))
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def get_current_ssid(runner: Callable[..., bytes] = subprocess.check_output) -> Optional[str]:
    try:
        output = runner(["netsh", "wlan", "show", "interfaces"])
    except FileNotFoundError as exc:
        raise RuntimeError("'netsh' is not available on this system; run this script on Windows.") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Could not read Wi-Fi interfaces using netsh.") from exc
    if isinstance(output, bytes):
        text = output.decode("utf-8", errors="replace")
    else:
        text = str(output)
    return parse_ssid(text)


def has_internet(
    http_get: Callable[..., object] = requests.get,
    timeout: float = 5.0,
    url: str = INTERNET_CHECK_URL,
) -> bool:
    try:
        response = http_get(url, timeout=timeout, allow_redirects=False)
        return getattr(response, "status_code", None) == 204
    except requests.RequestException:
        return False
    except Exception:
        return False


def portal_is_reachable(
    portal_url: str,
    http_get: Callable[..., object] = requests.get,
    timeout: float = 5.0,
) -> bool:
    try:
        response = http_get(portal_url, timeout=timeout, allow_redirects=True)
        status = getattr(response, "status_code", 0)
        return isinstance(status, int) and 200 <= status < 400
    except requests.RequestException:
        return False
    except Exception:
        return False


def create_driver(browser_config: BrowserConfig):
    if not hasattr(browser_config, "browser"):
        raise ConfigError("A BrowserConfig is required.")
    if browser_config.browser == "chromium":
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        options = webdriver.ChromeOptions()
        if browser_config.binary_path:
            options.binary_location = browser_config.binary_path
        if browser_config.headless:
            options.add_argument("--headless=new")
        if browser_config.driver_path:
            return webdriver.Chrome(service=Service(browser_config.driver_path), options=options)
        return webdriver.Chrome(options=options)

    if browser_config.browser == "firefox":
        from selenium import webdriver
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.service import Service

        options = Options()
        if browser_config.binary_path:
            options.binary_location = browser_config.binary_path
        if browser_config.headless:
            options.add_argument("-headless")
        if browser_config.driver_path:
            return webdriver.Firefox(service=Service(browser_config.driver_path), options=options)
        return webdriver.Firefox(options=options)

    raise ConfigError(f"Unsupported browser variant: {browser_config.browser}")


def perform_login(
    driver,
    config: PortalConfig,
    *,
    wait_factory=None,
    by=None,
    ec=None,
    log: Callable[[str], None] = print,
) -> bool:
    if wait_factory is None:
        from selenium.webdriver.support.ui import WebDriverWait as wait_factory
    if by is None:
        from selenium.webdriver.common.by import By as by
    if ec is None:
        from selenium.webdriver.support import expected_conditions as ec

    log("Opening campus Wi-Fi login page...")
    try:
        driver.get(config.portal_url)
        wait = wait_factory(driver, config.timeout)

        for xpath in LOGIN_NAV_XPATHS:
            wait.until(ec.element_to_be_clickable((by.XPATH, xpath))).click()

        username_field = wait.until(ec.element_to_be_clickable((by.XPATH, USERNAME_XPATH)))
        username_field.clear()
        username_field.send_keys(config.username)

        password_field = wait.until(ec.element_to_be_clickable((by.XPATH, PASSWORD_XPATH)))
        password_field.clear()
        password_field.send_keys(config.password)

        submit_button = wait.until(ec.element_to_be_clickable((by.XPATH, SUBMIT_XPATH)))
        submit_button.click()
        log("Login form submitted.")
        return True
    except Exception as exc:
        log(f"Login failed: {exc}")
        return False


def connect_and_login(config: PortalConfig, log: Callable[[str], None] = print) -> bool:
    driver = None
    try:
        log(f"Launching {config.browser.browser} browser...")
        driver = create_driver(config.browser)
        return perform_login(driver, config, log=log)
    except Exception as exc:
        log(f"Could not launch or complete the login flow: {exc}")
        return False
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass


def run_auto_login(
    config: PortalConfig,
    *,
    ssid_provider: Callable[[], Optional[str]] | None = None,
    internet_checker: Callable[[], bool] | None = None,
    portal_checker: Callable[[str], bool] | None = None,
    login_runner: Callable[[], bool] | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> str:
    ssid_provider = ssid_provider or get_current_ssid
    internet_checker = internet_checker or has_internet
    portal_checker = portal_checker or portal_is_reachable
    login_runner = login_runner or (lambda: connect_and_login(config, log=log))

    ssid = ssid_provider()
    if ssid != config.ssid:
        log(f"Not connected to target Wi-Fi '{config.ssid}' (current: {ssid or 'none'}). Skipping.")
        return "skipped"

    log(f"Connected to {ssid}. Checking internet access...")
    if internet_checker():
        log("Internet is already available; no login needed.")
        return "already_online"

    for attempt in range(1, config.attempts + 1):
        if portal_checker(config.portal_url):
            log(f"Portal reachable (attempt {attempt}/{config.attempts}). Starting login...")
            if login_runner():
                return "logged_in"
            log("Login attempt did not complete successfully.")
        else:
            log(f"Portal unreachable (attempt {attempt}/{config.attempts}).")
        if attempt < config.attempts:
            sleeper(config.retry_delay)

    log("Could not complete the Wi-Fi login after all attempts.")
    return "failed"


def run_cli(browser: str) -> int:
    try:
        config = get_config(browser)
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2

    print("AUS Wi-Fi AutoLogin")
    print(f"Browser: {config.browser.browser} · Portal: {config.portal_url} · SSID: {config.ssid}")
    try:
        result = run_auto_login(config)
    except Exception as exc:
        print(f"Unexpected error: {exc}")
        return 1
    return 0 if result in ("skipped", "already_online", "logged_in") else 1
