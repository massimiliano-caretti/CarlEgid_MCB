"""
The React libraries of 2026-12-16 in headless Chrome, offline: every request outside the page's own files is blocked
and recorded, and none may happen. One small component per library (three.js with OrbitControls, Chart.js,
framer-motion, clsx / tailwind-merge / class-variance-authority and cn, date-fns, react-day-picker with its style
sheet), and the UI components built on them driven with the keyboard: the calendar (react-day-picker), the toaster
(sonner), the carousel (embla-carousel-react), the command menu (cmdk) and the chart (recharts).
"""

from __future__ import annotations

import contextlib
import re

import pytest

from tests.unit.assistant.artifacts.kinds.page_driver import browser, render

playwright = pytest.importorskip("playwright.sync_api")

LOCAL = ("file://", "data:", "blob:", "about:")


@contextlib.contextmanager
def offline(tmp_path, code: str, locale: str = "en-US"):
    """(page, errors, outside) for a react page made of App.jsx; outside lists the blocked requests."""
    index = render(tmp_path / "page", "react", {"App.jsx": code}, "Libraries")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1100, "height": 800}, locale=locale)
            page = context.new_page()
            errors: list[str] = []
            outside: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda request: None if request.url.startswith(LOCAL) else outside.append(request.url))
            context.route(re.compile(r"^(?!file:|data:|blob:|about:)"), lambda route: route.abort())
            page.goto(index.as_uri())
            yield page, errors, outside
        finally:
            chrome.close()


def ready(page, errors, outside, selector: str = "#ready"):
    page.wait_for_selector(selector, state="attached")
    assert errors == [] and outside == []
    assert page.evaluate("document.getElementById('carlegid-error').hidden")


def rendered_ms(page) -> float:
    """When the component's first frame was drawn (react.js marks it), in ms from the navigation."""
    page.wait_for_function("performance.getEntriesByName('carlegid-rendered').length > 0")
    return page.evaluate("performance.getEntriesByName('carlegid-rendered')[0].startTime")


def focused(page) -> list:
    return page.evaluate("""(() => { const e = document.activeElement;
      return [e.getAttribute('role') || e.tagName.toLowerCase(), (e.getAttribute('aria-label') || e.textContent).trim()];
    })()""")


THREE = """import React, { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls";

export default function App() {
  const mount = useRef(null);
  const [state, setState] = useState("");
  useEffect(() => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(60, 1, 0.1, 100);
    camera.position.set(2, 2, 3);
    const cube = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshNormalMaterial());
    scene.add(cube);
    let renderer = null, drawn = "no-webgl";
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
      renderer.setSize(200, 200);
      mount.current.appendChild(renderer.domElement);
      const controls = new OrbitControls(camera, renderer.domElement);
      controls.update();
      renderer.render(scene, camera);
      drawn = "drawn:" + renderer.info.render.triangles;
    } catch (error) {
      drawn = "no-webgl";
    }
    const v = new THREE.Vector3(1, 2, 2);
    setState(THREE.REVISION + "|" + v.length() + "|" + drawn + "|" + typeof OrbitControls);
    return () => renderer && renderer.dispose();
  }, []);
  return <div><div ref={mount} />{state && <output id="ready">{state}</output>}</div>;
}
"""

CHART = """import React, { useEffect, useRef, useState } from "react";
import { Chart, registerables } from "chart.js";
Chart.register(...registerables);

export default function App() {
  const canvas = useRef(null);
  const [state, setState] = useState("");
  useEffect(() => {
    const chart = new Chart(canvas.current, {
      type: "bar", options: { animation: false, responsive: false },
      data: { labels: ["A", "B", "C"], datasets: [{ label: "Sales", data: [3, 7, 5], backgroundColor: "#3a7bd5" }] }
    });
    const pixels = canvas.current.getContext("2d").getImageData(0, 0, 300, 150).data;
    let painted = 0;
    for (let i = 3; i < pixels.length; i += 4) if (pixels[i] > 0) painted++;
    setState(chart.config.type + "|" + chart.data.datasets[0].data.length + "|" + (painted > 500));
    return () => chart.destroy();
  }, []);
  return <div><canvas ref={canvas} width="300" height="150" />{state && <output id="ready">{state}</output>}</div>;
}
"""

MOTION = """import React, { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { motion as m2 } from "motion/react";

export default function App() {
  const [shown, setShown] = useState(true);
  const [done, setDone] = useState(false);
  return (
    <div>
      <button onClick={() => setShown(!shown)}>Toggle</button>
      <AnimatePresence>
        {shown && <motion.div id="box" initial={{ opacity: 0, x: -20 }} animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0 }} transition={{ duration: 0.2 }} onAnimationComplete={() => setDone(true)}>Hello</motion.div>}
      </AnimatePresence>
      <m2.span id="same">{String(m2 === motion)}</m2.span>
      {done && <output id="ready">done</output>}
    </div>
  );
}
"""

CLASSES = """import React from "react";
import clsx from "clsx";
import { twMerge } from "tailwind-merge";
import { cva } from "class-variance-authority";
import { cn } from "@/lib/utils";
import { format, addDays, differenceInCalendarDays } from "date-fns";

const badge = cva("badge", { variants: { tone: { info: "bg-blue-100", warn: "bg-amber-100" } },
  defaultVariants: { tone: "info" } });

export default function App() {
  const day = new Date(2026, 11, 16);
  return (
    <ul>
      <li id="clsx">{clsx("a", { b: true, c: false }, ["d"])}</li>
      <li id="merge">{twMerge("px-2 py-1 px-4")}</li>
      <li id="cva">{badge({ tone: "warn" })}|{badge()}</li>
      <li id="cn">{cn("p-2 text-sm", false && "hidden", { "p-4": true })}</li>
      <li id="dates">{format(addDays(day, 3), "yyyy-MM-dd")}|{differenceInCalendarDays(addDays(day, 10), day)}</li>
      <output id="ready">ok</output>
    </ul>
  );
}
"""

DAY_PICKER = """import React, { useState } from "react";
import { DayPicker } from "react-day-picker";
import "react-day-picker/style.css";

export default function App() {
  const [day, setDay] = useState();
  return (
    <div>
      <DayPicker mode="single" selected={day} onSelect={setDay} defaultMonth={new Date(2026, 11, 1)} />
      <output id="ready">{day ? day.getDate() : "none"}</output>
    </div>
  );
}
"""


def test_three_draws_a_cube_offline_with_its_orbit_controls(tmp_path):
    with offline(tmp_path, THREE) as (page, errors, outside):
        ready(page, errors, outside)
        revision, length, drawn, controls = page.text_content("#ready").split("|")
        assert revision == "187" and length == "3" and controls == "function"
        assert drawn == "drawn:12" or drawn == "no-webgl"            # a headless build may lack WebGL
        assert rendered_ms(page) < 5000


def test_chart_js_draws_a_bar_chart_with_registerables(tmp_path):
    with offline(tmp_path, CHART) as (page, errors, outside):
        ready(page, errors, outside)
        assert page.text_content("#ready") == "bar|3|true"
        assert rendered_ms(page) < 5000


def test_framer_motion_animates_and_motion_react_is_the_same(tmp_path):
    with offline(tmp_path, MOTION) as (page, errors, outside):
        ready(page, errors, outside)
        assert page.evaluate("getComputedStyle(document.getElementById('box')).opacity") == "1"
        assert page.text_content("#same") == "true"
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")                                    # AnimatePresence lets it leave
        page.wait_for_selector("#box", state="detached")
        assert errors == [] and outside == []


def test_class_helpers_and_date_fns(tmp_path):
    with offline(tmp_path, CLASSES) as (page, errors, outside):
        ready(page, errors, outside)
        assert page.text_content("#clsx") == "a b d"
        assert page.text_content("#merge") == "py-1 px-4"
        assert page.text_content("#cva") == "badge bg-amber-100|badge bg-blue-100"
        assert page.text_content("#cn") == "text-sm p-4"                  # tailwind-merge: the later padding wins
        assert page.text_content("#dates") == "2026-12-19|10"


def test_react_day_picker_with_its_style_sheet(tmp_path):
    with offline(tmp_path, DAY_PICKER) as (page, errors, outside):
        ready(page, errors, outside)
        assert page.locator(".rdp-root").count() == 1
        assert page.evaluate("getComputedStyle(document.querySelector('.rdp-root')).getPropertyValue("
                             "'--rdp-accent-color').trim()") != ""
        page.click("button[data-day='2026-12-16'], td[data-day='2026-12-16'] button")
        assert page.text_content("#ready") == "16"


CALENDAR = """import React, { useState } from "react";
import { Calendar } from "@/components/ui/calendar";

export default function App() {
  const [date, setDate] = useState(new Date(2026, 11, 16));
  const [range, setRange] = useState();
  return (
    <main>
      <Calendar mode="single" selected={date} onSelect={setDate} defaultMonth={new Date(2026, 11, 1)} />
      <output id="ready">{date ? date.getFullYear() + "-" + (date.getMonth() + 1) + "-" + date.getDate() : "none"}</output>
      <Calendar mode="range" selected={range} onSelect={setRange} defaultMonth={new Date(2026, 0, 1)} numberOfMonths={2}
        className="second" />
      <output id="range">{range && range.from ? range.from.getDate() + "-" + (range.to ? range.to.getDate() : "") : ""}</output>
    </main>
  );
}
"""


def test_the_calendar_by_keyboard_in_the_page_language(tmp_path):
    with offline(tmp_path, CALENDAR, locale="it-IT") as (page, errors, outside):
        ready(page, errors, outside)
        first = page.locator(".cui-cal").first
        assert first.locator(".cui-cal-caption-label").text_content() == "dicembre 2026"   # Intl, the page language
        assert first.locator("th").first.text_content().lower().startswith("lun")       # the week starts on Monday
        assert first.locator(".cui-cal-nav-btn").first.get_attribute("aria-label") == "Mese precedente"
        assert first.locator(".cui-cal-selected button").text_content() == "16"
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")                                       # previous, next, then the selected day
        assert page.evaluate("document.activeElement.textContent") == "16"
        assert "dicembre" in focused(page)[1]                            # the day's label from Intl
        page.keyboard.press("ArrowRight")
        assert page.evaluate("document.activeElement.textContent") == "17"
        page.keyboard.press("ArrowDown")
        assert page.evaluate("document.activeElement.textContent") == "24"
        page.keyboard.press("Enter")
        assert page.text_content("#ready") == "2026-12-24"
        page.keyboard.press("PageDown")                                  # the next month, the same day
        assert first.locator(".cui-cal-caption-label").text_content() == "gennaio 2027"
        assert page.evaluate("document.activeElement.textContent") == "24"
        page.keyboard.press("Space")
        assert page.text_content("#ready") == "2027-1-24"
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Shift+Tab")
        assert focused(page) == ["button", "Mese precedente"]
        page.keyboard.press("Enter")
        assert first.locator(".cui-cal-caption-label").text_content() == "dicembre 2026"
        second = page.locator(".cui-cal.second")
        second.locator("button[data-day='2026-01-05']").click()
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Enter")
        assert page.text_content("#range") == "5-7"
        assert second.locator("[data-range-middle]").count() == 1
        assert errors == [] and outside == []


TOAST = """import React from "react";
import { Toaster } from "@/components/ui/sonner";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";

export default function App() {
  return (
    <main>
      <Button onClick={() => toast("Saved", { description: "Your changes are kept." })}>Save</Button>
      <Button onClick={() => toast.success("Sent")}>Send</Button>
      <Toaster closeButton duration={60000} />
      <output id="ready">ok</output>
    </main>
  );
}
"""


def test_the_toaster_by_keyboard(tmp_path):
    with offline(tmp_path, TOAST, locale="de-DE") as (page, errors, outside):
        ready(page, errors, outside)
        region = page.locator("section[aria-label]")
        assert region.get_attribute("aria-label").startswith("Benachrichtigungen")
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Save"]
        page.keyboard.press("Enter")
        toast = page.locator("[data-sonner-toast]")
        toast.wait_for()
        assert "Saved" in toast.text_content() and "Your changes are kept." in toast.text_content()
        page.keyboard.press("Tab")
        page.keyboard.press("Space")
        page.wait_for_function("document.querySelectorAll('[data-sonner-toast]').length === 2")
        page.keyboard.press("Alt+KeyT")                                  # sonner's own key: into the toasts
        assert page.evaluate("!!document.activeElement.closest('[data-sonner-toaster]')")
        close = page.locator("[data-sonner-toast] button[data-close-button]").first
        assert close.get_attribute("aria-label") == "Schließen"
        for _ in range(6):
            if page.evaluate("document.activeElement.hasAttribute('data-close-button')"):
                break
            page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Schließen"
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('[data-sonner-toast]:not([data-removed=true])').length === 1")
        assert errors == [] and outside == []


CAROUSEL = """import React, { useState } from "react";
import { Carousel, CarouselContent, CarouselItem, CarouselPrevious, CarouselNext } from "@/components/ui/carousel";

export default function App() {
  const [api, setApi] = useState();
  const [at, setAt] = useState(0);
  React.useEffect(() => {
    if (!api) return;
    const update = () => setAt(api.selectedScrollSnap());
    api.on("select", update);
    return () => api.off("select", update);
  }, [api]);
  return (
    <main style={{ padding: "2rem 4rem", width: 400 }}>
      <Carousel setApi={setApi} opts={{ duration: 5 }}>
        <CarouselContent>
          {[1, 2, 3].map((n) => <CarouselItem key={n}><div className="slide">Slide {n}</div></CarouselItem>)}
        </CarouselContent>
        <CarouselPrevious />
        <CarouselNext />
      </Carousel>
      <output id="ready">{api ? at : "none"}</output>
    </main>
  );
}
"""


def test_the_carousel_by_keyboard(tmp_path):
    with offline(tmp_path, CAROUSEL, locale="fr-FR") as (page, errors, outside):
        page.wait_for_function("document.getElementById('ready') && document.getElementById('ready').textContent === '0'")
        assert errors == [] and outside == []
        region = page.locator("[role=region][aria-roledescription=carousel]")
        assert region.count() == 1 and page.locator("[role=group][aria-roledescription=slide]").count() == 3
        previous = page.locator("[data-slot=carousel-previous]")
        assert previous.is_disabled() and previous.text_content() == "Diapositive précédente"
        page.keyboard.press("Tab")                                       # the previous button is disabled: next
        assert focused(page) == ["button", "Diapositive suivante"]
        page.keyboard.press("Enter")
        page.wait_for_function("document.getElementById('ready').textContent === '1'")
        page.keyboard.press("ArrowRight")                                # the arrows anywhere in the region
        page.wait_for_function("document.getElementById('ready').textContent === '2'")
        page.wait_for_function("document.querySelector('[data-slot=carousel-next]').disabled")   # at the end
        previous.focus()                                                 # a disabled button loses the focus
        assert focused(page) == ["button", "Diapositive précédente"]
        page.keyboard.press("ArrowLeft")
        page.wait_for_function("document.getElementById('ready').textContent === '1'")
        assert not previous.is_disabled()
        assert errors == [] and outside == []


COMMAND = """import React, { useState } from "react";
import { Command, CommandInput, CommandList, CommandEmpty, CommandGroup, CommandItem, CommandShortcut,
  CommandSeparator, CommandDialog } from "@/components/ui/command";
import { Button } from "@/components/ui/button";

export default function App() {
  const [picked, setPicked] = useState("");
  const [open, setOpen] = useState(false);
  return (
    <main>
      <Command className="inline" label="Actions">
        <CommandInput placeholder="Type a command" />
        <CommandList>
          <CommandEmpty>No results.</CommandEmpty>
          <CommandGroup heading="Files">
            <CommandItem onSelect={() => setPicked("new")}>New file<CommandShortcut>Ctrl+N</CommandShortcut></CommandItem>
            <CommandItem onSelect={() => setPicked("open")}>Open file</CommandItem>
          </CommandGroup>
          <CommandSeparator />
          <CommandGroup heading="View">
            <CommandItem onSelect={() => setPicked("zoom")}>Zoom in</CommandItem>
            <CommandItem disabled>Locked</CommandItem>
          </CommandGroup>
        </CommandList>
      </Command>
      <Button onClick={() => setOpen(true)}>Palette</Button>
      <CommandDialog open={open} onOpenChange={setOpen}>
        <CommandInput placeholder="Search everything" />
        <CommandList>
          <CommandItem onSelect={() => { setPicked("print"); setOpen(false); }}>Print</CommandItem>
          <CommandItem onSelect={() => { setPicked("share"); setOpen(false); }}>Share</CommandItem>
        </CommandList>
      </CommandDialog>
      <output id="ready">{picked}</output>
    </main>
  );
}
"""


def test_the_command_menu_and_its_dialog_by_keyboard(tmp_path):
    with offline(tmp_path, COMMAND, locale="es-ES") as (page, errors, outside):
        ready(page, errors, outside)
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.placeholder") == "Type a command"
        assert page.get_attribute(".inline [cmdk-input]", "role") == "combobox"
        active = "document.querySelector('.inline [cmdk-item][data-selected=true]').textContent"
        assert page.evaluate(active).startswith("New file")
        page.keyboard.press("ArrowDown")
        assert page.evaluate(active) == "Open file"
        assert page.get_attribute(".inline [cmdk-input]", "aria-activedescendant") == page.get_attribute(
            ".inline [cmdk-item][data-selected=true]", "id")
        page.keyboard.press("End")
        assert page.evaluate(active) == "Zoom in"                       # the disabled one is skipped
        page.keyboard.press("Enter")
        assert page.text_content("#ready") == "zoom"
        page.keyboard.type("zzqq")
        assert page.is_visible("text=No results.") and page.locator(".inline [cmdk-item]").count() == 0
        for _ in range(4):
            page.keyboard.press("Backspace")
        page.keyboard.type("open")
        assert page.evaluate(active) == "Open file"
        page.keyboard.press("Enter")
        assert page.text_content("#ready") == "open"

        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Palette"]
        page.keyboard.press("Enter")
        dialog = page.locator("[role=dialog]")
        dialog.wait_for()
        assert page.evaluate("document.getElementById(document.querySelector('[role=dialog]')"
                             ".getAttribute('aria-labelledby')).textContent") == "Buscar"
        assert page.evaluate("document.activeElement.placeholder") == "Search everything"
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        assert page.text_content("#ready") == "share" and dialog.count() == 0
        assert focused(page) == ["button", "Palette"]                   # focus back to what opened it
        page.keyboard.press("Enter")
        dialog.wait_for()
        page.keyboard.press("Escape")
        assert dialog.count() == 0 and focused(page) == ["button", "Palette"]
        assert errors == [] and outside == []


CHART_UI = """import React from "react";
import { Bar, BarChart, CartesianGrid, XAxis } from "recharts";
import { ChartContainer, ChartTooltip, ChartTooltipContent, ChartLegend,
  ChartLegendContent } from "@/components/ui/chart";

const data = [{ month: "Jan", desktop: 186, mobile: 80 }, { month: "Feb", desktop: 305, mobile: 200 },
  { month: "Mar", desktop: 237, mobile: 120 }];
const config = { desktop: { label: "Desktop", color: "#2563eb" },
  mobile: { label: "Mobile", theme: { light: "#60a5fa", dark: "#93c5fd" } } };

export default function App() {
  return (
    <div style={{ width: 600 }}>
      <ChartContainer config={config} className="min-h-[200px] w-full">
        <BarChart accessibilityLayer data={data}>
          <CartesianGrid vertical={false} />
          <XAxis dataKey="month" />
          <ChartTooltip content={<ChartTooltipContent />} />
          <ChartLegend content={<ChartLegendContent />} />
          <Bar dataKey="desktop" fill="var(--color-desktop)" radius={4} isAnimationActive={false} />
          <Bar dataKey="mobile" fill="var(--color-mobile)" radius={4} isAnimationActive={false} />
        </BarChart>
      </ChartContainer>
      <output id="ready">ok</output>
    </div>
  );
}
"""


def test_the_chart_draws_its_config_colours_and_tooltip(tmp_path):
    with offline(tmp_path, CHART_UI) as (page, errors, outside):
        ready(page, errors, outside, ".recharts-bar-rectangle")
        assert page.locator(".recharts-bar-rectangle").count() == 6
        chart = page.locator("[data-slot=chart]")
        assert chart.evaluate("e => getComputedStyle(e).getPropertyValue('--color-desktop').trim()") == "#2563eb"
        assert chart.evaluate("e => getComputedStyle(e).getPropertyValue('--color-mobile').trim()") == "#60a5fa"
        assert page.locator(".cui-chart-legend-item").all_text_contents() == ["Desktop", "Mobile"]
        box = page.locator(".recharts-bar-rectangle").first.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_selector(".cui-chart-tip")
        tip = page.text_content(".cui-chart-tip")
        assert "Jan" in tip and "Desktop" in tip and "186" in tip and "Mobile" in tip
        page.emulate_media(color_scheme="dark")
        assert chart.evaluate("e => getComputedStyle(e).getPropertyValue('--color-mobile').trim()") == "#93c5fd"
        assert errors == [] and outside == []
