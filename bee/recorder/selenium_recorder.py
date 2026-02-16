from __future__ import annotations
import json
import time
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.firefox.service import Service as FirefoxService

from selenium.common.exceptions import NoSuchWindowException, WebDriverException

# Selenium talks to the driver (chromedriver/msedgedriver/geckodriver) via HTTP.
# If the browser is closed (or the driver crashes / is killed), low-level
# urllib3/socket exceptions may leak (e.g. WinError 10054).
# We treat those as a normal "recording finished" condition instead of a crash.
try:
    import urllib3  # type: ignore
    _URLLIB3_PROTOCOL_ERR = urllib3.exceptions.ProtocolError
    _URLLIB3_MAXRETRY_ERR = urllib3.exceptions.MaxRetryError
except Exception:  # pragma: no cover
    _URLLIB3_PROTOCOL_ERR = ()  # type: ignore
    _URLLIB3_MAXRETRY_ERR = ()  # type: ignore


def _prune_empty_locator_lists(step: Dict[str, Any]) -> Dict[str, Any]:
    """Remove empty locator list fields to keep recording JSON clean.

    The runner should always use .get('fallbacks', []) / .get('candidates', []) so missing keys are OK.
    """
    if isinstance(step, dict):
        for k in ("fallbacks", "candidates"):
            v = step.get(k)
            if isinstance(v, list) and len(v) == 0:
                step.pop(k, None)
    return step



def _normalize_label(s: Any) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def _xpath_literal(s: str) -> str:
    """Return an XPath string literal for *any* text (handles quotes)."""
    if s is None:
        return '""'
    s = str(s)
    if '"' not in s:
        return f'"{s}"'
    if "'" not in s:
        return f"'{s}'"
    # Both quotes: use concat("a", '"', "b", ...)
    parts = []
    for part in s.split('"'):
        if part:
            parts.append(f'"{part}"')
        parts.append("'\"'")
    if parts and parts[-1] == "'\"'":
        parts = parts[:-1]
    return "concat(" + ", ".join(parts) + ")"


_LABEL_OK_RE = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9\s¿?¡!.,;:()\-]{1,40}$")


def _looks_like_real_button_label(raw_name: Any) -> bool:
    """Heuristic: only build text-based XPath when the name looks like a real UI label."""
    if raw_name is None:
        return False
    s_raw = str(raw_name)
    if "\n" in s_raw or "\r" in s_raw:
        return False
    s = _normalize_label(s_raw)
    if not s:
        return False
    low = s.lower()
    # Skip icon-like labels from material icons etc.
    if "_" in s or "chevron" in low or "arrow" in low or "icon" in low:
        return False
    return bool(_LABEL_OK_RE.match(s))


def _extract_attr_from_xpath(xpath: str, attr: str) -> str:
    if not xpath:
        return ""
    m = re.search(r"\[@" + re.escape(attr) + r"\s*=\s*(['\"])(.*?)\1\]", xpath)
    return (m.group(2) or "").strip() if m else ""


def _prefer_minimal_primary(action: str, name: str, ranked: List[Any], primary: Any) -> Any:
    """Choose a compact but robust *primary* locator.

    NOTE:
      - We avoid forcing text-only XPaths when attribute-based locators exist, because SPAs
        often have hidden duplicates (e.g., multiple "Siguiente" buttons in DOM).
      - Fallbacks/candidates are persisted separately.
    """
    act = (action or "").lower()
    nm_raw = name or ""
    nm = _normalize_label(nm_raw)

    # Click: allow a text-exact XPath ONLY if we don't have a stronger attribute-based locator.
    if act == "click" and _looks_like_real_button_label(nm_raw) and nm:
        has_strong_attr = False
        for c in (ranked or []):
            try:
                k = (getattr(c, "kind", "") or "").lower()
                v = (getattr(c, "value", "") or "")
            except Exception:
                continue

            if k == "xpath" and ("@data-testid" in v or "@id" in v or "@aria-label" in v or "@name" in v):
                has_strong_attr = True
                break
            if k == "css":
                vv = v.strip().lower()
                if vv.startswith("#") or "[data-testid" in vv or "[id=" in vv or "[aria-label" in vv or "[name" in vv:
                    has_strong_attr = True
                    break

        if not has_strong_attr:
            lit = _xpath_literal(nm)
            xp = f"//button[normalize-space(.)={lit}] | //*[@role='button' and normalize-space(.)={lit}]"
            return LocatorCandidate(kind="xpath", value=xp, score=4, meta={"strategy": "xpath:text-exact"})

    # Otherwise: keep the computed primary, or fall back to first ranked candidate.
    cand = primary or (ranked[0] if ranked else None)
    if cand is None:
        return None

    # If chosen is an absolute XPath, prefer a shorter stable candidate if available.
    try:
        k = (getattr(cand, "kind", "") or "").lower()
        v = (getattr(cand, "value", "") or "")
        if k == "xpath" and (v.startswith("/html") or v.count("/") > 20):
            for c in (ranked or []):
                vv = (getattr(c, "value", "") or "")
                if vv and (not vv.startswith("/html")):
                    cand = c
                    break
    except Exception:
        pass

    return cand
def _is_driver_connection_lost(exc: BaseException) -> bool:
    msg = repr(exc)
    # Windows: WinError 10054
    if "WinError 10054" in msg:
        return True
    # Common urllib3 wrappers
    if _URLLIB3_PROTOCOL_ERR and isinstance(exc, _URLLIB3_PROTOCOL_ERR):
        return True
    if _URLLIB3_MAXRETRY_ERR and isinstance(exc, _URLLIB3_MAXRETRY_ERR):
        return True
    # Socket/HTTP disconnects
    if isinstance(exc, ConnectionResetError):
        return True
    if "Connection aborted" in msg or "RemoteDisconnected" in msg:
        return True
    # Selenium WebDriverException variants when chrome dies
    if isinstance(exc, WebDriverException):
        low = msg.lower()
        if "disconnected" in low or "chrome not reachable" in low or "invalid session id" in low or "web view not found" in low:
            return True
    return False

def _install_recorder_persistently(driver) -> None:
    # Install recorder on current page and (Chrome/Edge) on all new documents via CDP.
    try:
        if hasattr(driver, "execute_cdp_cmd"):
            driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": _JS_RECORDER})
    except Exception:
        pass
    try:
        driver.execute_script(_JS_RECORDER)
    except Exception:
        pass

def _ensure_any_window(driver) -> bool:
    try:
        handles = driver.window_handles
    except Exception:
        return False
    if not handles:
        return False
    try:
        cur = driver.current_window_handle
    except Exception:
        cur = None
    if cur not in handles:
        try:
            driver.switch_to.window(handles[-1])
        except Exception:
            return False
    try:
        driver.switch_to.default_content()
    except Exception:
        pass
    return True

def _pull_events_incremental(driver) -> Optional[List[Dict[str, Any]]]:
    # Pull events from top buffer and clear it. Returns None if browser is gone.
    if not _ensure_any_window(driver):
        return None
    try:
        evs = driver.execute_script(
            "return (window.top && window.top.__beeEvents) ? window.top.__beeEvents : (window.__beeEvents || []);"
        ) or []
        try:
            driver.execute_script(
                "try { if (window.top && window.top.__beeEvents) { window.top.__beeEvents = []; } else { window.__beeEvents = []; } } catch(e){ try { window.__beeEvents = []; } catch(e2){} }"
            )
        except Exception:
            pass
        return [e for e in evs if isinstance(e, dict)]
    except Exception as e:
        # Browser/driver is gone -> end recording gracefully
        if _is_driver_connection_lost(e):
            return None
        # Anything else, don't fail the whole recording: treat it as end.
        return None

import os

from ..core.locators import rank_candidates, choose_primary
from ..core.models import RecordedStep, LocatorCandidate

_JS_RECORDER = r"""
(function(){
  if (window.__beeRecorderInstalled) return;
  window.__beeRecorderInstalled = true;

  function getTop(){ try { return window.top; } catch(e){ return null; } }

  function ensureSink(){
    var topw = getTop();
    if (topw){
      try {
        if (!topw.__beeEvents) topw.__beeEvents = [];
        if (!topw.__beeRecorderTopInstalled){
          topw.__beeRecorderTopInstalled = true;
          topw.__beeLastUrl = (topw.location && topw.location.href) ? topw.location.href : null;
          topw.addEventListener('message', function(evt){
            try {
              var d = evt.data || {};
              if (d && d.__beeEvent) topw.__beeEvents.push(d.__beeEvent);
            } catch(e){}
          }, true);
        }
        return { mode: "top", top: topw };
      } catch(e){}
    }
    if (!window.__beeEvents) window.__beeEvents = [];
    return { mode: "local", top: topw };
  }

  var sink = ensureSink();

  function pushEvent(ev){
    ev = ev || {};
    ev.ts = ev.ts || Date.now();
    ev.id = ev.id || (String(ev.ts) + "-" + Math.random().toString(16).slice(2));
    if (sink.mode === "top"){
      try { sink.top.__beeEvents.push(ev); return; } catch(e){}
    }
    try { window.__beeEvents.push(ev); } catch(e){}
    var topw = getTop();
    if (topw && topw !== window){
      try { topw.postMessage({__beeEvent: ev}, "*"); } catch(e){}
    }
  }

  function cssEscape(v){
    return (v||'').replace(/\\/g,'\\\\').replace(/"/g,'\\"');
  }

  // XPath helpers (exported to recording for manual stabilization)
  function xlit(s){
    s = String(s || "");
    if (s.indexOf("'") === -1) return "'" + s + "'";
    if (s.indexOf('"') === -1) return '"' + s + '"';
    var parts = s.split("'");
    var out = "concat(";
    for (var i=0; i<parts.length; i++){
      if (i>0) out += ",\"'\",";
      out += "'" + parts[i] + "'";
    }
    out += ")";
    return out;
  }

  function buildXPath(el){
    try {
      if (!el || el.nodeType !== 1) return null;

      var id = el.getAttribute && el.getAttribute("id");
      if (id) return '//*[@id=' + xlit(id) + ']';

      var dt = el.getAttribute && el.getAttribute("data-testid");
      if (dt) {
        try {
          var dtSel = '[data-testid="' + cssEscape(dt) + '"]';
          var dtCount = document.querySelectorAll(dtSel).length;
          if (dtCount === 1) return '//*[@data-testid=' + xlit(dt) + ']';
        } catch(e) {}
      }

      var aria = el.getAttribute && el.getAttribute("aria-label");
      if (aria) return '//*[@aria-label=' + xlit(aria) + ']';

      var nm = el.getAttribute && el.getAttribute("name");
      if (nm) return '//*[@name=' + xlit(nm) + ']';

      // Absolute fallback: /html/body/div[...]/...
      var segs = [];
      while (el && el.nodeType === 1){
        var tag = (el.tagName || "").toLowerCase();
        if (tag === "html"){ segs.unshift("html"); break; }
        if (tag === "body"){ segs.unshift("body"); el = el.parentNode; continue; }

        var i = 1;
        var sib = el.previousSibling;
        while (sib){
          if (sib.nodeType === 1 && sib.tagName === el.tagName) i++;
          sib = sib.previousSibling;
        }
        segs.unshift(tag + '[' + i + ']');
        el = el.parentNode;
        if (!el) break;
      }
      if (segs.length && segs[0] !== "html") segs.unshift("html");
      return "/" + segs.join("/");
    } catch(e){
      return null;
    }
  }


  function uniqueCountCSS(sel){
    try { return document.querySelectorAll(sel).length; } catch(e){ return 999; }
  }

  function buildCssPath(el){
    if (!el || el.nodeType !== 1) return null;
    var parts = [];
    while (el && el.nodeType === 1 && el !== document.documentElement){
      var part = el.tagName.toLowerCase();
      if (el.id){
        part += "#" + cssEscape(el.id);
        parts.unshift(part);
        break;
      }
      var dt = el.getAttribute && el.getAttribute('data-testid');
      if (dt) part += '[data-testid="' + cssEscape(dt) + '"]';
      else if (el.getAttribute && el.getAttribute('name')) part += '[name="' + cssEscape(el.getAttribute('name')) + '"]';
      else if (el.getAttribute && el.getAttribute('aria-label')) part += '[aria-label="' + cssEscape(el.getAttribute('aria-label')) + '"]';

      if (uniqueCountCSS(part) !== 1){
        var sib = el, i = 1;
        while ((sib = sib.previousElementSibling) != null){
          if (sib.tagName === el.tagName) i++;
        }
        part += ':nth-of-type(' + i + ')';
      }
      parts.unshift(part);
      el = el.parentElement;
    }
    return parts.join(' > ');
  }

  function textFor(el){
    try{
      var t = (el && el.innerText) ? String(el.innerText) : "";
      t = t.replace(/\s+/g,' ').trim();
      if (!t){
        t = (el && el.getAttribute) ? (el.getAttribute('aria-label') || el.getAttribute('name') || "") : "";
        t = String(t || "").replace(/\s+/g,' ').trim();
      }
      if (!t){
        t = (el && (el.value != null)) ? String(el.value) : "";
        t = t.replace(/\s+/g,' ').trim();
      }
      if (t.length > 60) t = t.slice(0,60);
      return t;
    } catch(e){ return ""; }
  }

  function buildContainsTextXPath(el){
    try{
      var t = textFor(el);
      if (!t) return null;
      var tag = (el.tagName || "").toLowerCase();
      if (tag === "input"){
        return "//input[contains(@value," + xlit(t) + ")]";
      }
      if (tag === "button" || tag === "a" || tag === "select" || tag === "textarea"){
        return "//" + tag + "[(contains(text()," + xlit(t) + ") or contains(normalize-space(.)," + xlit(t) + "))]";
      }
      var role = el.getAttribute && el.getAttribute("role");
      if (role === "button"){
        return "//*[@role='button' and (contains(text()," + xlit(t) + ") or contains(normalize-space(.)," + xlit(t) + "))]";
      }
      return "//*[contains(text()," + xlit(t) + ") or contains(normalize-space(.)," + xlit(t) + ")]";
    } catch(e){ return null; }
  }

  function candidatesFor(el){
    var out = [];
    try {
      // Primary: CSS path (as requested)
      var css = buildCssPath(el);
      if (css) out.push({kind:"css", value: css, score: 1});

      // Stable XPath fallbacks (attributes)
      var dt = el.getAttribute && el.getAttribute('data-testid');
      if (dt) {
        var dtSel = '[data-testid="' + cssEscape(dt) + '"]';
        var dtCount = 999;
        try { dtCount = document.querySelectorAll(dtSel).length; } catch(e) {}

        if (dtCount > 1) {
          // Inputs (especially checkbox/radio) do NOT have innerText; avoid normalize-space(.) predicates.
          var tagName = (el.tagName||"").toLowerCase();
          var inputType = (tagName === "input") ? String(el.getAttribute("type") || "").toLowerCase() : "";
          var id2 = el.getAttribute && el.getAttribute("id");
          var nm2 = el.getAttribute && el.getAttribute("name");
          var val2 = (el.value != null) ? String(el.value) : (el.getAttribute && el.getAttribute("value"));
          var pushed = false;

          if (tagName === "input") {
            var preds = [];
            if (id2) preds.push("@id=" + xlit(id2));
            if (nm2) preds.push("@name=" + xlit(nm2));
            if (val2) preds.push("@value=" + xlit(val2));
            if (preds.length) {
              out.push({kind:"xpath", value: "//*[@data-testid=" + xlit(dt) + " and (" + preds.join(" or ") + ")]", score: 3});
              pushed = true;

              // Checkbox/radio are often styled: label is the real clickable target.
              if (inputType === "checkbox" || inputType === "radio") {
                if (id2) out.push({kind:"xpath", value: "//label[@for=" + xlit(id2) + "]", score: 4});
                out.push({kind:"xpath", value: "//*[@data-testid=" + xlit(dt) + " and (" + preds.join(" or ") + ")]/ancestor::label[1]", score: 5});
              }
            }
          }

          if (!pushed) {
            var tdt = textFor(el);
            if (tdt) {
              var litdt = xlit(tdt);
              var pred = (tdt.length <= 20) ? ('normalize-space(.)=' + litdt) : ('contains(normalize-space(.),' + litdt + ')');
              out.push({kind:"xpath", value: "//*[@data-testid=" + xlit(dt) + " and " + pred + "]", score: 4});
            } else {
              try {
                var nodes = document.querySelectorAll(dtSel);
                var idx = 0;
                for (var j=0; j<nodes.length; j++){ if (nodes[j] === el) { idx = j+1; break; } }
                if (idx > 0) out.push({kind:"xpath", value: "(//*[@data-testid=" + xlit(dt) + "])[" + idx + "]", score: 5});
              } catch(e) {}
            }
          }
        } else {
          out.push({kind:"xpath", value: "//*[@data-testid=" + xlit(dt) + "]", score: 6});
          // Checkbox/radio label fallback even when unique
          try {
            var tagName2 = (el.tagName||"").toLowerCase();
            var inputType2 = (tagName2 === "input") ? String(el.getAttribute("type") || "").toLowerCase() : "";
            if (tagName2 === "input" && (inputType2 === "checkbox" || inputType2 === "radio")) {
              var idu = el.getAttribute && el.getAttribute("id");
              if (idu) out.push({kind:"xpath", value: "//label[@for=" + xlit(idu) + "]", score: 4});
              out.push({kind:"xpath", value: "//*[@data-testid=" + xlit(dt) + "]/ancestor::label[1]", score: 5});
            }
          } catch(e) {}}
      }

      var id = el.getAttribute && el.getAttribute('id');
      if (id) out.push({kind:"xpath", value: "//*[@id=" + xlit(id) + "]", score: 7});

      var aria = el.getAttribute && el.getAttribute('aria-label');
      if (aria) out.push({kind:"xpath", value: "//*[@aria-label=" + xlit(aria) + "]", score: 8});

      var nm = el.getAttribute && el.getAttribute('name');
      if (nm) out.push({kind:"xpath", value: "//*[@name=" + xlit(nm) + "]", score: 9});

      // Text-based XPath fallback
      var xpText = buildContainsTextXPath(el);
      if (xpText) out.push({kind:"xpath", value: xpText, score: 5});

      // CSS fallbacks (lower priority)
      if (id) out.push({kind:"css", value: "#" + cssEscape(id), score: 10});
      if (nm) out.push({kind:"css", value: (el.tagName||"").toLowerCase() + '[name="' + cssEscape(nm) + '"]', score: 11});

      // Absolute/generic XPath last
      var xp = buildXPath(el);
      if (xp) out.push({kind:"xpath", value: xp, score: 20});
    } catch(e){}
    return out;
  }

  function nameFor(el){
    try{
      var t = (el.innerText || el.value || (el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('name'))) || el.id || el.tagName || '').trim();
      return t.slice(0, 80) || (el.tagName||"element").toLowerCase();
    } catch(e){
      return "element";
    }
  }

  function maybePushNavigate(){
    try{
      var topw = getTop();
      var href = (topw && topw.location && topw.location.href) ? topw.location.href : location.href;
      if (topw){
        try {
          if (!topw.__beeLastUrl) topw.__beeLastUrl = href;
          if (topw.__beeLastUrl !== href){
            topw.__beeLastUrl = href;
            pushEvent({type:'navigate', url: href});
          }
          return;
        } catch(e){}
      }
      if (!window.__beeLastUrl) window.__beeLastUrl = location.href;
      if (window.__beeLastUrl !== location.href){
        window.__beeLastUrl = location.href;
        pushEvent({type:'navigate', url: location.href});
      }
    } catch(e){}
  }

  // SPA route changes
  try {
    var _ps = history.pushState;
    history.pushState = function(){ _ps.apply(this, arguments); maybePushNavigate(); };
    var _rs = history.replaceState;
    history.replaceState = function(){ _rs.apply(this, arguments); maybePushNavigate(); };
    window.addEventListener('hashchange', maybePushNavigate, true);
    window.addEventListener('popstate', maybePushNavigate, true);
    setInterval(maybePushNavigate, 500);
  } catch(e){}

  document.addEventListener('click', function(e){
    var el = e.target && e.target.closest ? e.target.closest('[data-testid],a,button,input,select,textarea,[role="button"],[role="textbox"],[role="combobox"]') : e.target;
    if (!el) return;
    maybePushNavigate();
    pushEvent({ type: 'click', tag: (el.tagName||'').toLowerCase(), name: nameFor(el), candidates: candidatesFor(el) });
  }, true);
  // Robust input capture (SPA-friendly): record on input (debounced) and on blur/change (final).
  var __beeLastFill = new WeakMap();
  var __beeFillTimers = new WeakMap();

  function __beePushFill(el){
    try {
      var tag = (el.tagName||'').toLowerCase();
      if (tag !== 'input' && tag !== 'textarea') return;
      if (tag === 'input') {
        var tp = String(el.getAttribute('type')||'').toLowerCase();
        if (tp === 'checkbox' || tp === 'radio') return;
      }
      var val = (el.value != null) ? String(el.value) : '';
      var last = __beeLastFill.get(el);
      if (last === val) return;
      __beeLastFill.set(el, val);
      pushEvent({ type: 'fill', tag: tag, name: nameFor(el), value: val, candidates: candidatesFor(el) });
    } catch(e){}
  }

  function __beeScheduleFill(el){
    try {
      var t = __beeFillTimers.get(el);
      if (t) clearTimeout(t);
      __beeFillTimers.set(el, setTimeout(function(){ __beePushFill(el); }, 450));
    } catch(e){}
  }

  document.addEventListener('input', function(e){
    var el = e.target;
    if (!el) return;
    var tag = (el.tagName||'').toLowerCase();
    if (tag !== 'input' && tag !== 'textarea') return;
    if (tag === 'input') {
      var tp = String(el.getAttribute('type')||'').toLowerCase();
      if (tp === 'checkbox' || tp === 'radio') return;
    }
    __beeScheduleFill(el);
  }, true);

  document.addEventListener('blur', function(e){
    var el = e.target;
    if (!el) return;
    var tag = (el.tagName||'').toLowerCase();
    if (tag !== 'input' && tag !== 'textarea') return;
    if (tag === 'input') {
      var tp = String(el.getAttribute('type')||'').toLowerCase();
      if (tp === 'checkbox' || tp === 'radio') return;
    }
    try {
      var t = __beeFillTimers.get(el);
      if (t) { clearTimeout(t); __beeFillTimers.delete(el); }
    } catch(e){}
    __beePushFill(el);
  }, true);

  document.addEventListener('change', function(e){
    var el = e.target;
    if (!el) return;
    var tag = (el.tagName||'').toLowerCase();
    if (tag !== 'input' && tag !== 'textarea') return;
    if (tag === 'input') {
      var tp = String(el.getAttribute('type')||'').toLowerCase();
      if (tp === 'checkbox' || tp === 'radio') return;
    }
    try {
      var t = __beeFillTimers.get(el);
      if (t) { clearTimeout(t); __beeFillTimers.delete(el); }
    } catch(e){}
    __beePushFill(el);
  }, true);

  document.addEventListener('change', function(e){
    var el = e.target;
    if (!el) return;
    var tag = (el.tagName||'').toLowerCase();
    if (tag !== 'select') return;
    pushEvent({ type: 'select', tag: tag, name: nameFor(el), value: el.value || '', candidates: candidatesFor(el) });
  }, true);

  maybePushNavigate();
})();
"""

def _service_from_env(browser: str):
    r"""If the environment provides a driver path, use it.
    NOTE: disabled by default. Set BEE_ALLOW_ENV_DRIVER=1 to enable.

    Windows-friendly:
      setx BEE_EDGEDRIVER "C:\path\msedgedriver.exe"
      setx BEE_GECKODRIVER "C:\path\geckodriver.exe"
    """
    b = (browser or "").lower()
    if b.startswith("chrome"):
        p = os.environ.get("BEE_CHROMEDRIVER") or os.environ.get("BEE_DRIVER_PATH")
        if p and Path(p).exists():
            return ChromeService(executable_path=str(p))
    if b.startswith("edge") or b.startswith("msedge"):
        p = os.environ.get("BEE_EDGEDRIVER") or os.environ.get("BEE_DRIVER_PATH")
        if p and Path(p).exists():
            return EdgeService(executable_path=str(p))
    if b.startswith("firefox") or b == "ff":
        p = os.environ.get("BEE_GECKODRIVER") or os.environ.get("BEE_DRIVER_PATH")
        if p and Path(p).exists():
            return FirefoxService(executable_path=str(p))
    return None

def _make_driver(browser: str, headless: bool = False):
    browser = (browser or "chrome").strip().lower()
    if browser in ("chrome", "google-chrome", "chromium"):
        options = ChromeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument("--start-maximized")
        options.add_argument("--log-level=3")
        options.add_experimental_option("excludeSwitches", ["enable-logging"])
        service = _service_from_env(browser)
        try:
            drv = webdriver.Chrome(options=options, service=service) if service else webdriver.Chrome(options=options)
        except Exception as e:
            raise RuntimeError(
                "Failed to start Chrome WebDriver. "
                "If Selenium Manager cannot download drivers (proxy/firewall), set env var BEE_CHROMEDRIVER to a local chromedriver.exe. "
                f"Original error: {e}"
            )

        try:
            drv.maximize_window()
        except Exception:
            pass
        return drv

    if browser in ("edge", "msedge"):
        options = EdgeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument("--start-maximized")
        options.add_argument("--log-level=3")
        try:
            options.add_experimental_option("excludeSwitches", ["enable-logging"])
        except Exception:
            pass
        service = _service_from_env(browser)
        try:
            drv = webdriver.Edge(options=options, service=service) if service else webdriver.Edge(options=options)
        except Exception as e:
            raise RuntimeError(
                "Failed to start Edge WebDriver. "
                "If Selenium Manager cannot download drivers (proxy/firewall), set env var BEE_EDGEDRIVER to a local msedgedriver.exe. "
                f"Original error: {e}"
            )

        try:
            drv.maximize_window()
        except Exception:
            pass
        return drv

    if browser in ("firefox", "ff"):
        options = FirefoxOptions()
        if headless:
            options.add_argument("--headless")
        service = _service_from_env(browser)
        try:
            drv = webdriver.Firefox(options=options, service=service) if service else webdriver.Firefox(options=options)
        except Exception as e:
            raise RuntimeError(
                "Failed to start Firefox WebDriver. "
                "If Selenium Manager cannot download drivers (proxy/firewall), set env var BEE_GECKODRIVER to a local geckodriver.exe. "
                f"Original error: {e}"
            )

        try:
            drv.maximize_window()
        except Exception:
            pass
        return drv

    raise ValueError(f"Unsupported browser: {browser}. Use chrome|edge|firefox")


def record(url: str, out_json: Path, headless: bool = False, seconds: Optional[int] = None, browser: str = "chrome") -> Path:
    """
    if os.getenv("BEE_ALLOW_ENV_DRIVER", "0") != "1":
        return None
Launch browser, inject recorder JS, and save captured events as steps JSON.
    If `seconds` is provided, recording stops automatically after that many seconds.

    browser: chrome | edge | firefox
    """
    out_json.parent.mkdir(parents=True, exist_ok=True)

    driver = _make_driver(browser=browser, headless=headless)
    collected_events: List[Dict[str, Any]] = []
    raw_events: List[Dict[str, Any]] = []

    try:
        try:
            try:
                driver.get(url)
            except WebDriverException as we:
                # Make a common connectivity issue actionable for the UI
                msg = str(we)
                if "ERR_INTERNET_DISCONNECTED" in msg:
                    raise RuntimeError(
                        "Browser has no Internet (VPN/proxy/disconnected). "
                        "Verify connectivity (and VPN if required) before recording."
                    ) from we
                raise
            _install_recorder_persistently(driver)
        except Exception as e:
            # If the driver/browser drops during startup, don't crash.
            if _is_driver_connection_lost(e):
                raw_events = collected_events
                return _write_steps(url, raw_events, out_json)
            raise

        start = time.time()
        print("Recording... interact with the browser. Close the browser window to stop.")
        last_reinject = 0.0

        while True:
            if seconds is not None and (time.time() - start) >= seconds:
                break

            # For Firefox (no CDP), re-inject periodically to survive navigations
            if browser.lower() == "firefox" and (time.time() - last_reinject) > 1.5:
                try:
                    driver.execute_script(_JS_RECORDER)
                except Exception:
                    pass
                last_reinject = time.time()

            try:
                new_events = _pull_events_incremental(driver)
            except Exception as e:
                if _is_driver_connection_lost(e):
                    break
                break

            if new_events is None:
                break
            if new_events:
                collected_events.extend(new_events)

            # Ping the session lightly; if connection is gone, stop.
            try:
                _ = driver.title
            except Exception as e:
                if _is_driver_connection_lost(e):
                    break
                break

            time.sleep(0.10)

        # last pull (best-effort)
        try:
            new_events = _pull_events_incremental(driver)
            if new_events:
                collected_events.extend(new_events)
        except Exception:
            pass

        raw_events = collected_events
    finally:
        try:
            driver.quit()
        except Exception:
            pass

    return _write_steps(url, raw_events, out_json)


def _write_steps(url: str, raw_events: List[Dict[str, Any]], out_json: Path) -> Path:
    """Convert raw JS events into enriched steps and write them to out_json.

    The output keeps:
      - primary: best locator (compact)
      - fallbacks: up to 3 alternatives (more robust replay)
      - candidates: small slice (debuggable; optional)
    """
    steps: List[Dict[str, Any]] = []

    # Always start with an explicit navigate/open.
    steps.append({"action": "navigate", "url": url, "name": "Open URL", "candidates": [], "meta": {}})

    for ev in raw_events:
        t = (ev.get("type") or "").lower()
        if t == "click":
            steps.append({
                "action": "click",
                "name": ev.get("name") or "click",
                "candidates": ev.get("candidates") or [],
                "meta": {"tag": ev.get("tag")}
            })
        elif t == "fill":
            steps.append({
                "action": "fill",
                "name": ev.get("name") or "fill",
                "value": ev.get("value", ""),
                "candidates": ev.get("candidates") or [],
                "meta": {"tag": ev.get("tag")}
            })
        elif t == "select":
            steps.append({
                "action": "select",
                "name": ev.get("name") or "select",
                "value": ev.get("value", ""),
                "candidates": ev.get("candidates") or [],
                "meta": {"tag": ev.get("tag")}
            })
        elif t == "navigate":
            steps.append({"action": "navigate", "name": "Open URL", "url": ev.get("url"), "candidates": [], "meta": {}})

    enriched: List[Dict[str, Any]] = []
    for s in steps:
        rs = RecordedStep(
            action=s.get("action"),
            name=s.get("name", "step"),
            value=s.get("value"),
            url=s.get("url"),
            meta=s.get("meta", {}) or {},
        )

        ranked = rank_candidates(s.get("candidates", []) or [])
        primary, fallbacks = choose_primary(ranked)

        rs.candidates = ranked
        rs.primary = primary
        rs.fallbacks = fallbacks

        primary_min = _prefer_minimal_primary(rs.action, rs.name, ranked, primary)
        rs.primary = primary_min

        step_obj: Dict[str, Any] = {
            "action": rs.action,
            "name": rs.name,
            "value": rs.value,
            "url": rs.url,
            "primary": asdict(primary_min) if primary_min else None,
        }

        # Normalize fields per action to keep JSON small and editable
        if rs.action == "navigate":
            step_obj["value"] = None
            step_obj["primary"] = None
        else:
            step_obj["url"] = None

        tag = (rs.meta or {}).get("tag")
        if tag:
            step_obj["meta"] = {"tag": tag}

        enriched.append(step_obj)

    out_json.write_text(json.dumps(enriched, indent=2, ensure_ascii=False), encoding="utf-8")

    try:
        _write_xpath_exports(out_json, enriched)
    except Exception:
        # exporting xpaths must never break recording
        pass

    return out_json
def _write_xpath_exports(out_json: Path, enriched_steps: List[Dict[str, Any]]) -> None:
    """Export editable XPath artifacts for the recorded steps.

    Outputs (under <project>/outputs/generated):
      - recorded_xpaths.json / recorded_xpaths.txt (compat, overwritten each recording)
      - recorded_xpaths__<recording>.json / recorded_xpaths__<recording>.txt (versioned)

    The JSON is intended to be *editable*. During replay, the UI/runner can load any non-empty
    'xpath' entries and try them first (see wizard.py xpath_override).
    """
    rp = out_json
    project_dir = None
    if rp.parent.name.lower() == "recordings":
        project_dir = rp.parent.parent
    else:
        for parent in rp.parents:
            if (parent / "outputs").exists():
                project_dir = parent
                break
    if project_dir is None:
        project_dir = rp.parent

    gen_dir = project_dir / "outputs" / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)

    # sanitize recording name for filenames
    stem = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (out_json.stem or "recording")).strip("_") or "recording"

    payload = {
        "recording_path": str(out_json),
        "recording_name": out_json.name,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "steps": []
    }

    def _xpath_list(step: Dict[str, Any], limit: int = 5) -> List[Dict[str, Any]]:
        items = []

        # Prefer ranked candidates if present (older formats)
        for c in (step.get("candidates") or []):
            if (c.get("kind") or "").lower() != "xpath":
                continue
            val = (c.get("value") or "").strip()
            if not val:
                continue
            try:
                sc = int(c.get("score", 999))
            except Exception:
                sc = 999
            meta = c.get("meta") or {}
            strategy = (meta.get("strategy") or "").strip()
            items.append({"value": val, "score": sc, "strategy": strategy})

        # Minimal format: fall back to primary xpath
        if not items:
            p = step.get("primary") or {}
            if (p.get("kind") or "").lower() == "xpath":
                val = (p.get("value") or "").strip()
                if val:
                    meta = p.get("meta") or {}
                    strategy = (meta.get("strategy") or "").strip()
                    try:
                        sc = int(p.get("score", 1))
                    except Exception:
                        sc = 1
                    items.append({"value": val, "score": sc, "strategy": strategy})

        # De-dup by value, keep best score
        best = {}
        for it in items:
            v = it["value"]
            if v not in best or it["score"] < best[v]["score"]:
                best[v] = it
        items = sorted(best.values(), key=lambda d: (d["score"], len(d["value"])))

        return items[:limit]

    def _best_xpath(step: Dict[str, Any]) -> str:
        xps = _xpath_list(step, limit=1)
        return xps[0]["value"] if xps else ""

    def _py_str(s: str) -> str:
        # json.dumps returns a properly escaped Python string literal with double quotes
        return json.dumps(s, ensure_ascii=False)

    def _python_line(item: Dict[str, Any]) -> str:
        action = (item.get("action") or "").lower()
        xp = item.get("xpath") or ""
        if not xp:
            return ""
        if action == "click":
            return f'element = driver.find_element(By.XPATH, {_py_str(xp)})'
        if action == "fill":
            val = item.get("value") or ""
            return f'element = driver.find_element(By.XPATH, {_py_str(xp)})  # send_keys={_py_str(str(val))}'
        if action == "select":
            val = item.get("value") or ""
            return f'element = driver.find_element(By.XPATH, {_py_str(xp)})  # select value={_py_str(str(val))}'
        return f'element = driver.find_element(By.XPATH, {_py_str(xp)})'

    # Build payload
    for idx, st in enumerate(enriched_steps, start=1):
        action = (st.get("action") or "").lower()
        name = (st.get("name") or "").strip()

        # only export xpaths for interactive steps; still keep navigate for numbering consistency
        xps = _xpath_list(st, limit=5)
        best_xpath = xps[0]["value"] if xps else ""
        best_strategy = xps[0].get("strategy") if xps else ""

        item = {
            "idx": idx,
            "action": action,
            "name": name,
            "xpath": best_xpath,
            "xpath_strategy": best_strategy,
            "xpaths": xps,
            "primary": st.get("primary"),
            "fallbacks": st.get("fallbacks"),
        }
        if "value" in st:
            item["value"] = st.get("value")

        item["python"] = _python_line(item)
        payload["steps"].append(item)

    # Write compat filenames (last recording wins)
    (gen_dir / "recorded_xpaths.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    # Versioned
    (gen_dir / f"recorded_xpaths__{stem}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    # TXT formats
    def _render_txt(pl: Dict[str, Any]) -> str:
        lines = []
        for item in pl.get("steps", []):
            idx = item.get("idx", 0)
            action = item.get("action", "")
            name = item.get("name", "")
            xp = item.get("xpath") or ""
            strat = (item.get("xpath_strategy") or "").strip()
            py = item.get("python") or ""
            try:
                idx_int = int(idx)
            except Exception:
                idx_int = 0
            lines.append(f"{idx_int:02d}. {action} | {name}")
            if strat:
                lines.append(f"    strategy: {strat}")
            lines.append(f"    xpath: {xp}")
            if py:
                lines.append(f"    python: {py}")
            lines.append("")
        return "\n".join(lines)

    (gen_dir / "recorded_xpaths.txt").write_text(_render_txt(payload), encoding="utf-8")
    (gen_dir / f"recorded_xpaths__{stem}.txt").write_text(_render_txt(payload), encoding="utf-8")

    # Python snippets (minimal, user-editable)
    py_lines = [
        "# Auto-generated by BEE recorder",
        "from selenium.webdriver.common.by import By",
        "from selenium.webdriver.support.ui import Select  # optional for <select>",
        "",
    ]
    for item in payload.get("steps", []):
        idx = item.get("idx", 0)
        action = item.get("action", "")
        name = item.get("name", "")
        xp = item.get("xpath") or ""
        py = item.get("python") or ""
        if not xp or not py:
            continue
        try:
            idx_int = int(idx)
        except Exception:
            idx_int = 0
        py_lines.append(f"# {idx_int:02d}. {action} | {name}")
        py_lines.append(py)
        py_lines.append("")

    (gen_dir / f"recorded_xpaths__{stem}__snippets.txt").write_text("\n".join(py_lines), encoding="utf-8")
