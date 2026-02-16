import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except Exception:
        return float(default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, str(default))))
    except Exception:
        return int(default)


def _is_disabled(el) -> bool:
    """Best-effort disabled check across native + ARIA + CSS."""
    try:
        d = el.get_attribute("disabled")
        if d is not None and str(d).lower() not in ("false", "0", ""):
            return True
        aria = el.get_attribute("aria-disabled")
        if aria and str(aria).lower() == "true":
            return True
        cls = (el.get_attribute("class") or "").lower()
        if "disabled" in cls:
            return True
    except Exception:
        return False
    return False


def _is_strong_locator(kind: str, value: str) -> bool:
    v = (value or "").lower()
    k = (kind or "").lower()
    if "data-testid" in v or "@data-testid" in v:
        return True
    if "@id=" in v or "//*[@id=" in v or v.startswith("#"):
        return True
    if k == "css" and (v.startswith("#") or "[data-testid" in v or "[id=" in v):
        return True
    return False


def _augment_locators(kind: str, value: str) -> List[Tuple[str, str]]:
    """
    Return extra locators to try (best-effort), to improve robustness for text buttons etc.
    """
    extras: List[Tuple[str, str]] = []
    k = (kind or "").lower()
    v = value or ""

    # If xpath targets data-testid, also try CSS (faster)
    if k == "xpath":
        m = re.search(r"@data-testid\s*=\s*['\"]([^'\"]+)['\"]", v)
        if m:
            tid = m.group(1)
            extras.append(("css", f'[data-testid="{tid}"]'))

    # Text buttons: exact -> contains (more tolerant)
    if k == "xpath" and 'normalize-space(.)="Siguiente"' in v:
        extras.append((
            "xpath",
            "//button[contains(normalize-space(.),\"Siguiente\")] | //*[@role='button' and contains(normalize-space(.),\"Siguiente\")]"
        ))
    if k == "xpath" and 'normalize-space(.)="Continuar"' in v:
        extras.append((
            "xpath",
            "//button[contains(normalize-space(.),\"Continuar\")] | //*[@role='button' and contains(normalize-space(.),\"Continuar\")]"
        ))
    if k == "xpath" and 'normalize-space(.)="Comenzar registro"' in v:
        extras.append((
            "xpath",
            "//button[contains(normalize-space(.),\"Comenzar registro\")] | //*[@role='button' and contains(normalize-space(.),\"Comenzar registro\")]"
        ))

    return extras


def _first_visible(elements):
    for el in elements or []:
        try:
            if el.is_displayed():
                return el
        except Exception:
            continue
    return None


def _scroll_center(driver: WebDriver, el) -> None:
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center', inline:'center', behavior:'instant'});",
            el
        )
    except Exception:
        pass


def highlight_element(driver: WebDriver, el, ms: int = 650, thickness_px: float = 1.5, color: str = "#00C853") -> None:
    """
    Draw a green rectangle around the element for visual replay/debug.
    Controlled by env vars:
      - BEE_HIGHLIGHT=1 (default) / 0
      - BEE_HIGHLIGHT_MS (default 650)
    """
    if os.getenv("BEE_HIGHLIGHT", "1") != "1":
        return
    try:
        ms = int(float(os.getenv("BEE_HIGHLIGHT_MS", str(ms))))
    except Exception:
        pass

    js = r"""
    const el = arguments[0];
    const ms = arguments[1];
    const thickness = arguments[2];
    const color = arguments[3];
    if (!el) return;

    const prevOutline = el.style.outline;
    const prevOffset = el.style.outlineOffset;

    el.style.outline = `${thickness}px solid ${color}`;
    el.style.outlineOffset = "1px";

    window.setTimeout(() => {
        try {
            el.style.outline = prevOutline;
            el.style.outlineOffset = prevOffset;
        } catch(e) {}
    }, ms);
    """
    try:
        driver.execute_script(js, el, int(ms), float(thickness_px), str(color))
    except Exception:
        return


def _semantic_candidates(name: str) -> List[Tuple[str, str]]:
    """
    Heuristics for common "Next/Previous" buttons and icon-only buttons.
    Used only when there is no strong locator.
    """
    n = (name or "").strip().lower()
    out: List[Tuple[str, str]] = []

    if n in {"siguiente", "next", "chevron_right", "arrow_forward"}:
        out.extend([
            ("xpath", "//*[self::button or self::a][@matsteppernext or @cdksteppernext or @mat-stepper-next or @cdk-stepper-next]"),
            ("xpath", "//*[self::button or @role='button'][contains(@aria-label,'Siguiente') or contains(@aria-label,'Next') or contains(@title,'Siguiente') or contains(@title,'Next')]"),
            ("xpath", "//button[contains(normalize-space(.),'Siguiente') or contains(normalize-space(.),'Next')]"),
            ("xpath", "//*[@role='button'][contains(normalize-space(.),'Siguiente') or contains(normalize-space(.),'Next')]"),
        ])

    if n in {"anterior", "previous", "prev", "chevron_left", "arrow_back"}:
        out.extend([
            ("xpath", "//*[self::button or self::a][@matstepperprevious or @cdkstepperprevious or @mat-stepper-previous or @cdk-stepper-previous]"),
            ("xpath", "//*[self::button or @role='button'][contains(@aria-label,'Anterior') or contains(@aria-label,'Previous') or contains(@title,'Anterior') or contains(@title,'Previous')]"),
            ("xpath", "//button[contains(normalize-space(.),'Anterior') or contains(normalize-space(.),'Previous')]"),
            ("xpath", "//*[@role='button'][contains(normalize-space(.),'Anterior') or contains(normalize-space(.),'Previous')]"),
        ])

    return out


def _try_find(driver: WebDriver, kind: str, value: str, *, timeout: float) -> Any:
    """
    Wait up to `timeout` and return a *visible* element when possible.
    """
    by = By.XPATH if kind == "xpath" else By.CSS_SELECTOR
    wait = WebDriverWait(driver, timeout, poll_frequency=_env_float("BEE_POLL", 0.2))
    # Wait for at least one match
    elements = wait.until(lambda d: d.find_elements(by, value))
    el = _first_visible(elements) or (elements[0] if elements else None)
    if el is None:
        raise RuntimeError("no elements")
    return el


def _wait_overlay_gone(driver: WebDriver, max_wait: float = 4.0) -> None:
    """
    Best-effort: wait for typical overlays/spinners that intercept clicks.
    Controlled by BEE_WAIT_OVERLAY=1 (default), BEE_OVERLAY_WAIT seconds.
    """
    if os.getenv("BEE_WAIT_OVERLAY", "1") != "1":
        return
    max_wait = min(float(max_wait), _env_float("BEE_OVERLAY_WAIT", 4.0))
    if max_wait <= 0:
        return

    # Common overlays/backdrops/spinners in React/Angular apps
    overlay_css = [
        ".cdk-overlay-backdrop.cdk-overlay-backdrop-showing",
        ".cdk-overlay-container .cdk-overlay-backdrop",
        "[data-testid*='loading']",
        "[aria-busy='true']",
        ".MuiBackdrop-root",
        ".MuiCircularProgress-root",
        ".spinner",
        ".loading",
        ".overlay",
        ".backdrop",
    ]

    end = time.time() + max_wait
    while time.time() < end:
        try:
            found = False
            for sel in overlay_css:
                els = driver.find_elements(By.CSS_SELECTOR, sel)
                for e in els:
                    try:
                        if e.is_displayed():
                            found = True
                            break
                    except Exception:
                        continue
                if found:
                    break
            if not found:
                return
        except Exception:
            return
        time.sleep(0.2)


def find_with_fallbacks(
    driver: WebDriver,
    selector_pack: Optional[Dict[str, Any]],
    *,
    name: Optional[str] = None,
    timeout: Optional[float] = None,
):
    """
    Find an element using primary+fallback selectors with a TOTAL timeout budget.
    """
    if timeout is None:
        timeout = _env_float("BEE_FIND_TIMEOUT", 12.0)

    primary_budget = min(_env_float("BEE_PRIMARY_TIMEOUT", 5.0), timeout)
    fallback_budget = min(_env_float("BEE_FALLBACK_TIMEOUT", 2.0), timeout)
    semantic_budget = min(_env_float("BEE_SEMANTIC_TIMEOUT", 1.25), timeout)

    if not selector_pack:
        raise RuntimeError(f"No selector pack for element: {name or 'unknown'}")

    tries: List[Tuple[str, str, float]] = []
    has_strong = False

    primary = selector_pack.get("primary") or {}
    pk = (primary.get("kind") or "").lower()
    pv = primary.get("value") or ""
    if pk and pv:
        tries.append((pk, pv, primary_budget))
        has_strong = has_strong or _is_strong_locator(pk, pv)
        for ek, ev in _augment_locators(pk, pv):
            tries.append((ek, ev, min(primary_budget, 2.5)))
            has_strong = has_strong or _is_strong_locator(ek, ev)

    for fb in (selector_pack.get("fallbacks") or []):
        fk = (fb.get("kind") or "").lower()
        fv = fb.get("value") or ""
        if fk and fv:
            tries.append((fk, fv, fallback_budget))
            has_strong = has_strong or _is_strong_locator(fk, fv)
            for ek, ev in _augment_locators(fk, fv):
                tries.append((ek, ev, min(fallback_budget, 2.0)))
                has_strong = has_strong or _is_strong_locator(ek, ev)

    # Optional semantic candidates (only if no strong locator; also can be disabled via env)
    use_sem = os.getenv("BEE_SEMANTIC_FALLBACK", "1") == "1"
    if use_sem and (not has_strong) and name:
        for kind, val in _semantic_candidates(name):
            tries.append((kind, val, semantic_budget))

    last_err = None
    t_end = time.time() + float(timeout)

    for kind, value, budget in tries:
        remaining = max(0.15, t_end - time.time())
        t = min(float(budget), remaining)

        try:
            el = _try_find(driver, kind, value, timeout=t)
            if el is not None:
                return el
        except Exception as e:
            last_err = e

    raise RuntimeError(f"Element not found: {name or ''} (tries={len(tries)}) last_err={last_err}")


def click_safely(
    driver: WebDriver,
    selector_pack: Optional[Dict[str, Any]],
    *,
    name: str,
    timeout: Optional[float] = None,
):
    """
    Robust click:
      - find (with total-budget)
      - scroll to center
      - wait overlays gone
      - wait enabled
      - click(): ActionChains: JS: elementFromPoint click
    """
    if timeout is None:
        timeout = _env_float("BEE_CLICK_TIMEOUT", 25.0)

    retries = _env_int("BEE_CLICK_RETRIES", 4)
    after_sleep = _env_float("BEE_AFTER_CLICK_SLEEP", 0.15)
    end = time.time() + float(timeout)

    last_err = None

    for attempt in range(1, retries + 1):
        remaining = end - time.time()
        if remaining <= 0:
            break

        try:
            el = find_with_fallbacks(driver, selector_pack, name=name, timeout=min(remaining, 10.0))

            _scroll_center(driver, el)
            highlight_element(driver, el)

            _wait_overlay_gone(driver, max_wait=min(remaining, 4.0))

            # Wait for enabled
            enabled_wait = min(_env_float("BEE_ENABLED_WAIT", 8.0), remaining)
            t0 = time.time()
            while _is_disabled(el) and (time.time() - t0) < enabled_wait:
                time.sleep(0.2)
                try:
                    el = find_with_fallbacks(driver, selector_pack, name=name, timeout=1.0)
                    _scroll_center(driver, el)
                except Exception:
                    pass

            # Attempt native click
            try:
                el.click()
                time.sleep(after_sleep)
                return
            except Exception as e:
                last_err = e

            # Attempt ActionChains click (better for custom buttons)
            try:
                ActionChains(driver).move_to_element(el).pause(0.05).click(el).perform()
                time.sleep(after_sleep)
                return
            except Exception as e:
                last_err = e

            # Attempt JS click (often bypasses overlays)
            try:
                driver.execute_script("arguments[0].click();", el)
                time.sleep(after_sleep)
                return
            except Exception as e:
                last_err = e

            # Last resort: click center via elementFromPoint (top-most element)
            try:
                driver.execute_script(r"""
                  const el = arguments[0];
                  const r = el.getBoundingClientRect();
                  const x = Math.floor(r.left + r.width/2);
                  const y = Math.floor(r.top + r.height/2);
                  const top = document.elementFromPoint(x, y);
                  if (top) {
                    top.click();
                    return true;
                  }
                  el.click();
                  return true;
                """, el)
                time.sleep(after_sleep)
                return
            except Exception as e:
                last_err = e

        except Exception as e:
            last_err = e

        time.sleep(min(0.45, 0.12 * attempt))

    raise RuntimeError(f"Click failed for '{name}': {last_err}")


def screenshot_step(driver: WebDriver, step_name: str, out_dir: Optional[str] = None) -> str:
    if out_dir is None:
        out_dir = os.getenv("BEE_EVID_OUTDIR", "outputs/evidences")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in ("-","_") else "_" for ch in step_name)[:80]
    path = str(Path(out_dir) / f"{safe}.png")
    driver.save_screenshot(path)
    return path
