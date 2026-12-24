# AUS Wi-Fi AutoLogin

Python automation for signing in to **Assam University, Silchar's** "CAMPUS CONNECT AUS" Wi-Fi portal with Selenium. It checks whether you are connected to the right SSID, sees whether internet access already works, and only opens a browser to fill the portal login form when needed.

This is a small personal automation project for my own campus connection. It uses your own credentials from environment variables and does not bypass any authentication, network controls or university policy.

## What changed in this rebuild

The first working version was two similar scripts (Brave/Chrome and Firefox) that validated configuration at import time and duplicated the login flow. I refactored it so:

- Shared logic lives in `aus_wifi_core.py`; the two scripts are small launchers for the Chromium/Brave and Firefox variants.
- Credentials and machine-specific paths are read from environment variables at run time, not evaluated when the module is imported.
- BrowserDriver paths are optional when Selenium Manager can resolve the driver; custom Brave/Firefox binary paths remain supported.
- Configuration validation gives clear messages for missing credentials, invalid URLs and bad numeric settings.
- Retry and timeout behaviour is configurable; browser sessions close cleanly in a `finally` block.
- Logging never prints the password.
- Connectivity and portal checks use injectable functions, so the logic can be tested without opening a browser or touching the live portal.
- Unit tests cover SSID parsing, config validation, reachability checks, retry logic and login-form filling with a fake WebDriver.

## How it works

1. Read configuration from environment variables.
2. Run `netsh wlan show interfaces` (Windows) and parse the connected SSID. If it is not `CAMPUS CONNECT AUS` (or your `AUS_WIFI_SSID`), skip without opening a browser.
3. Request `https://www.google.com/generate_204`. A `204` response means internet already works — exit without logging in.
4. Check whether the portal URL responds (2xx/3xx). Retry a configurable number of times with a delay if it is not reachable yet.
5. Launch Selenium with the configured browser, click through the portal login links, enter username/password into the form, submit, and close the browser.
6. Return a clear outcome: `skipped`, `already_online`, `logged_in` or `failed` (CLI exit code `0` for the first three, `1` on failure, `2` on configuration errors).

## Requirements

- Windows 10/11 (the SSID check uses `netsh`; Wi-Fi drivers and Task Scheduler steps are Windows-oriented)
- Python 3.10+ (tested on Python 3.12)
- Brave or Chrome (Chromium variant) or Firefox
- Selenium and Requests:

```bash
pip install -r requirements.txt
```

Included libraries: `selenium>=4.0.0`, `requests>=2.25.0`.

## Configuration

Set these environment variables in your user or system environment (never commit real values):

| Variable | Required | Purpose |
| --- | --- | --- |
| `aus_wifi_username` (or `AUS_WIFI_USERNAME`) | Yes | Your campus Wi-Fi username |
| `aus_wifi_password` (or `AUS_WIFI_PASSWORD`) | Yes | Your campus Wi-Fi password |
| `AUS_WIFI_PORTAL_URL` | No | Portal URL; defaults to the AUS portal (`http://122.252.242.93/`) |
| `AUS_WIFI_SSID` | No | Target Wi-Fi name; defaults to `CAMPUS CONNECT AUS` |
| `AUS_WIFI_HEADLESS` | No | Set to `1`/`true` to run the browser headless |
| `AUS_WIFI_TIMEOUT_SECONDS` | No | Selenium explicit-wait timeout (default `10`) |
| `AUS_WIFI_ATTEMPTS` | No | Portal reachability/login attempts (1–20; default `5`) |
| `AUS_WIFI_RETRY_DELAY` | No | Delay in seconds between attempts (default `2`) |
| `BRAVE_BROWSER_PATH` | Chromium variant | Optional path to Brave/Chrome executable; omit to use Selenium's default browser resolution |
| `CHROME_DRIVER_PATH` | Chromium variant | Optional path to ChromeDriver; omit to let Selenium Manager find/download a matching driver |
| `FIREFOX_BROWSER_PATH` | Firefox variant | Optional path to `firefox.exe` |
| `GECKO_DRIVER_PATH` | Firefox variant | Optional path to `geckodriver.exe`; omit to let Selenium Manager resolve it |

The original environment variable names (`aus_wifi_username`, `aus_wifi_password`, `BRAVE_BROWSER_PATH`, `CHROME_DRIVER_PATH`, `FIREFOX_BROWSER_PATH`, `GECKO_DRIVER_PATH`) continue to work.

PowerShell example for the current session (replace placeholders locally; do not paste real credentials into files you commit):

```powershell
$env:aus_wifi_username = "your-username"
$env:aus_wifi_password = "your-password"
$env:BRAVE_BROWSER_PATH = "C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
python AUS_wifi_connect.py
```

If your browser and driver are discoverable by Selenium, only the username and password variables are required.

## Usage

```bash
# Brave/Chrome (Chromium) variant
python AUS_wifi_connect.py

# Firefox variant
python AUS_wifi_connect_firefox.py
```

The browser opens the portal, completes the login form, then closes. If the portal page changes its layout, update the XPath constants in `aus_wifi_core.py`.

### Windows Task Scheduler (optional)

The scripts were originally triggered automatically when Windows connects to the campus Wi-Fi, using an event-based task:

1. Open **Task Scheduler** → **Create Task**.
2. **Triggers → New → On an event → Custom** and paste:

```xml
<QueryList>
  <Query Id="0" Path="Microsoft-Windows-WLAN-AutoConfig/Operational">
    <Select Path="Microsoft-Windows-WLAN-AutoConfig/Operational">
      *[System[Provider[@Name='Microsoft-Windows-WLAN-AutoConfig'] and (EventID=8001)]]
      and *[EventData[Data[@Name='SSID']='CAMPUS CONNECT AUS']]
    </Select>
  </Query>
</QueryList>
```

3. **Actions → Start a program**: set Program to your Python executable (for example `pythonw.exe` for no console window) and Arguments to the full path of `AUS_wifi_connect.py`. Set **Start in** to the repository folder.
4. Set "Run only when user is logged on" if the browser needs your desktop session; store credentials as user environment variables, not in the task command line.

### Optional: stop Windows auto-opening the portal

Windows captive-portal probing can open the login page by itself in addition to the automation. If you want only the script to open it, you can disable active probing from an elevated terminal (and revert it later if needed):

```bat
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\NlaSvc\Parameters\Internet" /v EnableActiveProbing /t REG_DWORD /d 0 /f
```

To undo:

```bat
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\NlaSvc\Parameters\Internet" /v EnableActiveProbing /t REG_DWORD /d 1 /f
```

This changes Windows network behaviour; skipping it is completely fine.

## Tests

Tests use fake HTTP responses and a fake WebDriver, so they do not open a browser or contact the real portal:

```bash
python -m unittest discover -s tests -v
```

Coverage includes:

- Parsing Windows `netsh` SSID output and handling missing/unknown SSID.
- Config defaults, environment aliases, validation errors, custom browser paths and headless settings.
- Internet check (requires HTTP 204) and portal reachability checks.
- Login orchestration: wrong SSID skip, already-online skip, login success, portal retries, failed attempts and login failure retries.
- Form-filling sequence with a fake driver, including clearing/filling username and password and submitting without logging the password.
- CLI configuration failure exit code.

The live portal is not tested from automated builds because it is a campus network service and credentials are private.

## Project structure

```text
aus-wifi-autologin/
├── aus_wifi_core.py                  # Config, SSID parsing, checks, Selenium flow, retries
├── AUS_wifi_connect.py               # Thin Chromium/Brave launcher
├── AUS_wifi_connect_firefox.py       # Thin Firefox launcher
├── tests/
│   └── test_aus_wifi_core.py         # Unit tests with fakes/mocks
├── requirements.txt                  # selenium, requests
├── LICENSE                           # MIT
└── README.md
```

## Security and limitations

- Use this only with your own Wi-Fi account and in line with Assam University's network usage rules.
- Credentials are read from environment variables and are not printed or stored by the scripts. Do not hardcode them or commit `.env` files.
- The portal URL is plain HTTP on the campus network; if the university changes the portal, update `AUS_WIFI_PORTAL_URL` and the XPath constants.
- The portal layout may change over time. If the login stops working, check the XPaths in `aus_wifi_core.py` first with browser developer tools.
- Selenium version and browser/driver compatibility can change; use Selenium Manager (omit driver paths) or supply matching ChromeDriver/GeckoDriver paths.
- The script has only been designed for Windows because SSID detection uses `netsh`; it does not attempt to bypass captive portals, VPNs, MAC randomisation or any access controls.
- If the portal adds CAPTCHA/MFA or changes login steps, manual sign-in may be required.

## License

MIT — see [LICENSE](LICENSE).
