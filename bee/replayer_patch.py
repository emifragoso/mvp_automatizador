from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import re

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver, WebElement
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException,
    StaleElementReferenceException,
    ElementClickInterceptedException,
    ElementNotInteractableException,
    JavascriptException,
)


@dataclass
class Locator:
    by: By
    value: str
    score: int = 0
    kind: str = ""
    source: str = ""  # primary / fallback / expanded / heuristic


def _by_from_kind(kind: str) -> Optional[By]:
    k = (kind or "").lower()
    if k == "xpath":
        return By.XPATH
    if k == "css":
        return By.CSS_SELECTOR
    if k == "id":
        return By.ID
    if k == "name":
        return By.NAME
    if k == "tag":
        return By.TAG_NAME
    return None


def _xpath_literal(s: str) -> str:
    """Build a safe XPath string literal."""
    s = s or ""
    if '"' not in s:
        return f'"{s}"'
    if "'" not in s:
        return f"'{s}'"
    # both quotes present: use concat and insert a double quote between parts
    parts = s.split('"')
    concat_parts = []
    for i, part in enumerate(parts):
        if part:
            concat_parts.append(f'"{part}"')
        if i != len(parts) - 1:
            concat_parts.append("'" + '"' + "'")  # a literal double quote
    return "concat(" + ",".join(concat_parts) + ")"

def _safe_text(s: str) -> str:
    return " ".join((s or "").replace("\n", " ").split()).strip()

def _extract_data_testid(locators: List[Locator]) -> Optional[str]:
    """Best-effort extraction of data-testid from existing locator values."""
    for loc in locators:
        v = loc.value or ""
        # XPath form: @data-testid='x' or @data-testid="x"
        m = re.search(r'@data-testid\s*=\s*[\"\']([^\"\']+)[\"\']', v)
        if m:
            return m.group(1)
        # CSS form: [data-testid="x"]
        m = re.search(r'\[data-testid\s*=\s*[\"\']([^\"\']+)[\"\']\]', v)
        if m:
            return m.group(1)
    return None


def _expand_locators_from_entry(entry: Dict[str, Any], source: str) -> List[Locator]:
    out: List[Locator] = []
    kind = entry.get("kind")
    value = (entry.get("value") or "").strip()
    score = int(entry.get("score") or 0)
    by = _by_from_kind(kind)
    if not by or not value:
        return out

    out.append(Locator(by=by, value=value, score=score, kind=kind, source=source))

    # XPath texto exacto -> contains()
    if by == By.XPATH and 'normalize-space(.)="' in value:
        try:
            text_exact = value.split('normalize-space(.)="', 1)[1].split('"', 1)[0]
            text_exact = _safe_text(text_exact)
            if text_exact:
                v_contains = value.replace(
                    f'normalize-space(.)="{text_exact}"',
                    f'contains(normalize-space(.),"{text_exact}")'
                )
                if v_contains != value:
                    out.append(Locator(by=By.XPATH, value=v_contains, score=score + 1, kind="xpath", source="expanded"))
        except Exception:
            pass

    # XPath data-testid -> agrega CSS equivalente
    if by == By.XPATH and "data-testid" in value:
        import re
        m = re.search(r"data-testid\s*=\s*['\"]([^'\"]+)['\"]", value)
        if m:
            tid = m.group(1).strip()
            if tid:
                out.append(Locator(by=By.CSS_SELECTOR, value=f'[data-testid="{tid}"]', score=score + 2, kind="css", source="expanded"))

    return out


def build_locator_chain(event: Dict[str, Any]) -> List[Locator]:
    """Build locator chain for an event.

    Fast-by-default: if the event provides a primary locator (and optional explicit fallbacks),
    we ONLY use those. Heuristics by text are used only when primary is missing.
    """
    chain: List[Locator] = []

    primary = event.get("primary") or {}
    if primary:
        chain += _expand_locators_from_entry(primary, source="primary")

    # Keep backward-compat: allow explicit fallbacks if present
    for fb in (event.get("fallbacks") or []):
        chain += _expand_locators_from_entry(fb, source="fallback")

    # If we already have locators, don't add heuristic expansions (keeps replay fast)
    if chain:
        seen = set()
        out: List[Locator] = []
        for loc in chain:
            key = (loc.by, loc.value)
            if key not in seen:
                seen.add(key)
                out.append(loc)
        return out

    # Heuristics only when there is no primary locator
    name = _safe_text(event.get("name") or "")
    tag = (event.get("meta") or {}).get("tag") or "*"
    tag = tag if tag else "*"

    if name:
        chain.append(Locator(
            by=By.XPATH,
            value=f'//{tag}[normalize-space(.)="{name}"] | //*[@role="button" and normalize-space(.)="{name}"]',
            score=999,
            kind="xpath",
            source="heuristic",
        ))
        chain.append(Locator(
            by=By.XPATH,
            value=f'//{tag}[contains(normalize-space(.),"{name}")] | //*[@role="button" and contains(normalize-space(.),"{name}")]',
            score=1000,
            kind="xpath",
            source="heuristic",
        ))

    seen = set()
    out: List[Locator] = []
    for loc in chain:
        key = (loc.by, loc.value)
        if key not in seen:
            seen.add(key)
            out.append(loc)
    return out



def wait_dom_ready(driver: WebDriver, timeout: int = 20) -> None:
    WebDriverWait(driver, timeout).until(lambda d: d.execute_script("return document.readyState") == "complete")


def highlight_element(driver: WebDriver, el: WebElement, ms: int = 650,
                      thickness_px: float = 1.5, color: str = "#00C853") -> None:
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
    except JavascriptException:
        pass


def _scroll_center(driver: WebDriver, el: WebElement) -> None:
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center', inline:'center', behavior:'instant'});",
            el
        )
    except JavascriptException:
        pass


def find_element_with_fallbacks(driver: WebDriver, locators: List[Locator],
                                timeout: int = 12) -> Tuple[WebElement, Locator]:
    """Resuelve el elemento con un presupuesto de tiempo TOTAL (no por-locator).

    Esto reduce mucho el tiempo en suites con muchos locators/expansiones.
    """
    last_exc: Optional[Exception] = None

    # Fast path: 1 pase sin waits (muy rápido cuando el elemento ya está en DOM)
    for loc in locators:
        try:
            els = driver.find_elements(loc.by, loc.value)
            for el in els:
                if el.is_displayed() and el.is_enabled():
                    return el, loc
        except Exception as e:
            last_exc = e

    def _probe(d: WebDriver):
        nonlocal last_exc
        for loc in locators:
            try:
                els = d.find_elements(loc.by, loc.value)
                for el in els:
                    if el.is_displayed() and el.is_enabled():
                        return (el, loc)
            except Exception as e:
                last_exc = e
        return False

    try:
        el, loc = WebDriverWait(driver, timeout, poll_frequency=0.25,
                                ignored_exceptions=(StaleElementReferenceException,)).until(_probe)
        # Intentar asegurar clickabilidad, sin bloquear demasiado
        try:
            WebDriverWait(driver, min(2, timeout), poll_frequency=0.2,
                          ignored_exceptions=(StaleElementReferenceException,)).until(
                EC.element_to_be_clickable((loc.by, loc.value))
            )
        except Exception:
            pass
        return el, loc
    except TimeoutException as e:
        raise TimeoutException(
            f"No se encontró elemento con {len(locators)} locators (timeout total={timeout}s). Último error: {last_exc}"
        ) from e



def robust_fill(driver: WebDriver, el: WebElement, value: Any, highlight_ms: int = 650) -> None:
    _scroll_center(driver, el)
    highlight_element(driver, el, ms=highlight_ms, thickness_px=1.5, color="#00C853")

    try:
        el.click()
    except Exception:
        pass

    s = "" if value is None else str(value)

    # Limpieza robusta (CTRL+A + BACKSPACE) + clear() fallback
    try:
        el.send_keys(Keys.CONTROL, "a")
        el.send_keys(Keys.BACKSPACE)
    except Exception:
        try:
            el.clear()
        except Exception:
            pass

    el.send_keys(s)

    # Disparar eventos para frameworks SPA
    try:
        driver.execute_script(
            "arguments[0].dispatchEvent(new Event('input', {bubbles:true}));"             "arguments[0].dispatchEvent(new Event('change', {bubbles:true}));",
            el,
        )
    except Exception:
        pass


def replay_fill_event(driver: WebDriver, event: Dict[str, Any], timeout: int = 12) -> None:
    locators = build_locator_chain(event)
    el, _ = find_element_with_fallbacks(driver, locators, timeout=timeout)
    robust_fill(driver, el, event.get('value'), highlight_ms=700)


def replay_select_event(driver: WebDriver, event: Dict[str, Any], timeout: int = 12) -> None:
    locators = build_locator_chain(event)
    el, _ = find_element_with_fallbacks(driver, locators, timeout=timeout)
    _scroll_center(driver, el)
    highlight_element(driver, el, ms=650, thickness_px=1.5, color="#00C853")

    val = "" if event.get('value') is None else str(event.get('value'))

    try:
        Select(el).select_by_value(val)
        return
    except Exception:
        pass

    try:
        Select(el).select_by_visible_text(val)
        return
    except Exception:
        pass

    # Fallback: set value via JS
    try:
        driver.execute_script(
            "arguments[0].value = arguments[1];"             "arguments[0].dispatchEvent(new Event('change', {bubbles:true}));",
            el,
            val,
        )
    except Exception:
        pass


def robust_click(driver: WebDriver, el: WebElement, highlight_ms: int = 650) -> None:
    _scroll_center(driver, el)
    highlight_element(driver, el, ms=highlight_ms, thickness_px=1.5, color="#00C853")

    try:
        el.click()
        return
    except (ElementClickInterceptedException, ElementNotInteractableException, StaleElementReferenceException):
        pass

    try:
        driver.execute_script("arguments[0].click();", el)
        return
    except (JavascriptException, StaleElementReferenceException):
        pass

    # Ultimo intento: focus + click
    driver.execute_script("arguments[0].focus();", el)
    driver.execute_script("arguments[0].click();", el)


def replay_click_event(driver: WebDriver, event: Dict[str, Any], timeout: int = 12) -> None:
    locators = build_locator_chain(event)
    el, used = find_element_with_fallbacks(driver, locators, timeout=timeout)
    # Si quieres, imprime el locator que funcionó:
    # print(f"[CLICK] using {used.source}:{used.kind} => {used.value}")
    robust_click(driver, el, highlight_ms=700)


def replay_navigate_event(driver: WebDriver, event: Dict[str, Any], timeout: int = 20) -> None:
    url = event.get("url")
    if not url:
        return
    driver.get(url)
    wait_dom_ready(driver, timeout=timeout)


def run_events(driver: WebDriver, events: List[Dict[str, Any]], timeout: int = 15) -> None:
    """Ejecuta los eventos grabados.

    Nota: 'timeout' es un presupuesto por step (resolución + acción). La resolución de locators
    tiene timeout total (no por-candidato).
    """
    for idx, ev in enumerate(events, start=1):
        action = (ev.get('action') or ev.get('type') or '').lower().strip()
        name = ev.get('name') or ev.get('meta', {}).get('name') or ''

        if action in ('navigate',):
            replay_navigate_event(driver, ev, timeout=max(10, timeout))
            continue

        # Asegura DOM listo sin bloquear demasiado (SPA suele estar 'complete')
        try:
            wait_dom_ready(driver, timeout=min(15, max(8, timeout)))
        except Exception:
            pass

        if action in ('click',):
            replay_click_event(driver, ev, timeout=timeout)
        elif action in ('fill',):
            replay_fill_event(driver, ev, timeout=timeout)
        elif action in ('select',):
            replay_select_event(driver, ev, timeout=timeout)
        else:
            # eventos no soportados todavía
            continue
