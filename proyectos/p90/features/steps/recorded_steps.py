from behave import given, when
from selenium.webdriver.common.by import By
from bee.runtime.browser import open_browser
from bee.runtime.actions import find_with_fallbacks, screenshot_step, click_safely, highlight_element, _scroll_center

@given('I open "{url}"')
def step_open(context, url):
    context.driver = open_browser()
    context.driver.get(url)
    screenshot_step(context.driver, "STEP_00_open")

@when('I navigate to "{url}"')
def step_nav(context, url):
    context.driver.get(url)
    screenshot_step(context.driver, "STEP_nav")

@when('I click "{name}"')
def step_click(context, name):
    sel = context.selectors.get(name)
    click_safely(context.driver, sel, name=name)
    screenshot_step(context.driver, f"STEP_click_{safe(name)}")

@when('I type "{text}" into "{name}"')
def step_type(context, text, name):
    sel = context.selectors.get(name)
    el = find_with_fallbacks(context.driver, sel, name=name)
    el.clear()
    el.send_keys(text)
    screenshot_step(context.driver, f"STEP_type_{safe(name)}")

@when('I select "{value}" from "{name}"')
def step_select(context, value, name):
    from selenium.webdriver.support.ui import Select
    sel = context.selectors.get(name)
    el = find_with_fallbacks(context.driver, sel, name=name)
    Select(el).select_by_value(value)
    screenshot_step(context.driver, f"STEP_select_{safe(name)}")

def safe(s: str) -> str:
    import re
    s = re.sub(r'[^a-zA-Z0-9_-]+','_', s.strip())
    return s[:40]
