from __future__ import annotations

import os
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.firefox.service import Service as FirefoxService


def _driver_from_env(browser: str) -> str | None:
    """Use a local driver only if explicitly provided via env vars."""
    b = (browser or "chrome").strip().lower()

    p = (os.environ.get("BEE_DRIVER_PATH") or "").strip()
    if p:
        return p

    if b in ("edge", "msedge"):
        p = (os.environ.get("BEE_EDGEDRIVER") or "").strip()
        return p or None

    if b in ("firefox", "ff"):
        p = (os.environ.get("BEE_GECKODRIVER") or "").strip()
        return p or None

    p = (os.environ.get("BEE_CHROMEDRIVER") or "").strip()
    return p or None


def _service(browser: str, driver_path: str | None, driver_log: str | None):
    """Create a Selenium Service for the target browser, with optional log output."""
    b = (browser or "").lower()
    if not driver_path:
        return None

    log_output = None
    if driver_log:
        try:
            Path(driver_log).parent.mkdir(parents=True, exist_ok=True)
            log_output = str(driver_log)
        except Exception:
            log_output = None

    if b.startswith("edge") or b.startswith("msedge"):
        try:
            return EdgeService(executable_path=str(driver_path), log_output=log_output)
        except TypeError:
            return EdgeService(executable_path=str(driver_path))
    if b.startswith("firefox") or b == "ff":
        try:
            return FirefoxService(executable_path=str(driver_path), log_output=log_output)
        except TypeError:
            return FirefoxService(executable_path=str(driver_path))
    try:
        return ChromeService(executable_path=str(driver_path), log_output=log_output)
    except TypeError:
        return ChromeService(executable_path=str(driver_path))


def open_browser(headless: bool = False):
    """Open a Selenium WebDriver.

    Default behavior: rely on Selenium Manager (Selenium 4.6+) to resolve the compatible driver
    for the selected browser (Chrome/Edge/Firefox). This avoids waiting on webdriver-manager
    downloads in restricted networks.

    Env vars:
      - BEE_BROWSER: chrome|edge|firefox (default chrome)
      - BEE_DRIVER_PATH / BEE_CHROMEDRIVER / BEE_EDGEDRIVER / BEE_GECKODRIVER: optional explicit local driver path
      - BEE_DRIVER_LOG: optional driver log file
    """
    browser = (os.environ.get("BEE_BROWSER") or "chrome").strip().lower()
    driver_log = (os.environ.get("BEE_DRIVER_LOG") or "").strip() or None

    driver_path = _driver_from_env(browser)

    if browser in ("edge", "msedge"):
        options = EdgeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument("--start-maximized")
        options.add_argument("--disable-gpu")
        options.add_argument("--disable-extensions")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--no-sandbox")
        try:
            options.add_argument("--log-level=3")
            options.add_experimental_option("excludeSwitches", ["enable-logging"])
        except Exception:
            pass
        service = _service(browser, driver_path, driver_log)
        return webdriver.Edge(options=options, service=service) if service else webdriver.Edge(options=options)

    if browser in ("firefox", "ff"):
        options = FirefoxOptions()
        if headless:
            options.add_argument("--headless")
        service = _service(browser, driver_path, driver_log)
        return webdriver.Firefox(options=options, service=service) if service else webdriver.Firefox(options=options)

    # default: chrome
    options = ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--no-sandbox")
    try:
        options.add_argument("--log-level=3")
        options.add_experimental_option("excludeSwitches", ["enable-logging"])
    except Exception:
        pass
    service = _service(browser, driver_path, driver_log)
    return webdriver.Chrome(options=options, service=service) if service else webdriver.Chrome(options=options)
