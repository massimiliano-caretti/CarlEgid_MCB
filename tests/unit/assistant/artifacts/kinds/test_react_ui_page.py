"""
CarlEgid's UI components (react_ui.py) in headless Chrome, used as a model writes them (shadcn/ui's names), driven
with the keyboard only: one page with many of them (form fields, select, slider, tabs, dialog, menu, tooltip,
accordion, scroll area) and one with the overlays and groups (alert dialog, sheet, popover, radio group, toggle,
collapsible, the menu's check, radio and sub items). Roles and aria states, focus moves and returns, Escape, the
light and dark theme, the dialog's Close label in the viewer's language, the exports of every module.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds import react_ui
from tests.unit.assistant.artifacts.kinds.page_driver import opened

playwright = pytest.importorskip("playwright.sync_api")

FORM = """import React, { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { Slider } from "@/components/ui/slider";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Dialog, DialogTrigger, DialogContent, DialogHeader, DialogTitle, DialogDescription,
  DialogFooter } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider } from "@/components/ui/tooltip";
import { Accordion, AccordionItem, AccordionTrigger, AccordionContent } from "@/components/ui/accordion";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import { Progress } from "@/components/ui/progress";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";

export default function App() {
  const [plan, setPlan] = useState("");
  const [volume, setVolume] = useState([40]);
  const [agree, setAgree] = useState(false);
  const [alerts, setAlerts] = useState(true);
  const [picked, setPicked] = useState("none");
  const [saved, setSaved] = useState(0);
  return (
    <TooltipProvider>
      <Card className={cn("demo", saved > 0 && "saved")}>
        <CardHeader><CardTitle>Settings</CardTitle><CardDescription>One place.</CardDescription></CardHeader>
        <CardContent>
          <Label htmlFor="name">Project name</Label>
          <Input id="name" placeholder="Untitled" />
          <Checkbox id="agree" checked={agree} onCheckedChange={setAgree} />
          <Label htmlFor="agree">I agree</Label>
          <Switch checked={alerts} onCheckedChange={setAlerts} aria-label="Alerts" />
          <Badge variant="secondary">{agree ? "agreed" : "pending"}</Badge>
          <Label htmlFor="volume">Volume</Label>
          <Slider id="volume" value={volume} onValueChange={setVolume} max={100} step={5} />
          <Select value={plan} onValueChange={setPlan}>
            <SelectTrigger aria-label="Plan"><SelectValue placeholder="Choose a plan" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="free">Free</SelectItem>
              <SelectItem value="pro">Pro</SelectItem>
              <SelectItem value="team">Team</SelectItem>
            </SelectContent>
          </Select>
          <Progress value={volume[0]} aria-label="Done" />
        </CardContent>
        <CardFooter>
          <Dialog>
            <DialogTrigger asChild><Button variant="outline">Open dialog</Button></DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Save changes</DialogTitle>
                <DialogDescription>They are kept in this page.</DialogDescription>
              </DialogHeader>
              <Input aria-label="Dialog field" />
              <DialogFooter><Button onClick={() => setSaved(saved + 1)}>Save</Button></DialogFooter>
            </DialogContent>
          </Dialog>
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost">Menu</Button></DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuLabel>Actions</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => setPicked("copy")}>Copy</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setPicked("move")}>Move</DropdownMenuItem>
              <DropdownMenuItem disabled>Locked</DropdownMenuItem>
              <DropdownMenuItem variant="destructive" onSelect={() => setPicked("delete")}>Delete</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Tooltip>
            <TooltipTrigger asChild><Button size="icon" aria-label="Help">?</Button></TooltipTrigger>
            <TooltipContent>Help text</TooltipContent>
          </Tooltip>
          <output id="state">{plan}|{picked}|{saved}|{String(agree)}|{String(alerts)}|{volume[0]}</output>
        </CardFooter>
      </Card>
      <Tabs defaultValue="one">
        <TabsList>
          <TabsTrigger value="one">One</TabsTrigger>
          <TabsTrigger value="two">Two</TabsTrigger>
          <TabsTrigger value="three" disabled>Three</TabsTrigger>
        </TabsList>
        <TabsContent value="one">First panel</TabsContent>
        <TabsContent value="two">Second panel</TabsContent>
      </Tabs>
      <Accordion type="single" collapsible>
        <AccordionItem value="a"><AccordionTrigger>First question</AccordionTrigger>
          <AccordionContent>First answer</AccordionContent></AccordionItem>
        <AccordionItem value="b"><AccordionTrigger>Second question</AccordionTrigger>
          <AccordionContent>Second answer</AccordionContent></AccordionItem>
      </Accordion>
      <ScrollArea style={{ height: 80 }}>{Array.from({ length: 30 }, (_, i) => <p key={i}>Row {i + 1}</p>)}</ScrollArea>
      <Table><TableHeader><TableRow><TableHead>Item</TableHead></TableRow></TableHeader>
        <TableBody><TableRow><TableCell>Apples</TableCell></TableRow></TableBody></Table>
      <Alert variant="destructive"><AlertTitle>Heads up</AlertTitle><AlertDescription>Look.</AlertDescription></Alert>
      <Avatar><AvatarFallback>AB</AvatarFallback></Avatar>
    </TooltipProvider>
  );
}
"""

OVERLAYS = """import React, { useState } from "react";
import { Button } from "@/components/ui/button";
import { AlertDialog, AlertDialogTrigger, AlertDialogContent, AlertDialogHeader, AlertDialogTitle,
  AlertDialogDescription, AlertDialogFooter, AlertDialogCancel, AlertDialogAction } from "@/components/ui/alert-dialog";
import { Sheet, SheetTrigger, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Popover, PopoverTrigger, PopoverContent } from "@/components/ui/popover";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Toggle } from "@/components/ui/toggle";
import { Collapsible, CollapsibleTrigger, CollapsibleContent } from "@/components/ui/collapsible";
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuCheckboxItem, DropdownMenuRadioGroup,
  DropdownMenuRadioItem, DropdownMenuSub, DropdownMenuSubTrigger, DropdownMenuSubContent,
  DropdownMenuItem } from "@/components/ui/dropdown-menu";

export default function App() {
  const [size, setSize] = useState("m");
  const [bold, setBold] = useState(false);
  const [grid, setGrid] = useState(true);
  const [sort, setSort] = useState("name");
  const [done, setDone] = useState("");
  return (
    <main>
      <AlertDialog>
        <AlertDialogTrigger asChild><Button variant="destructive">Delete all</Button></AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Delete everything?</AlertDialogTitle>
            <AlertDialogDescription>This cannot be undone.</AlertDialogDescription></AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => setDone("deleted")}>Delete</AlertDialogAction></AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <Sheet>
        <SheetTrigger asChild><Button variant="outline">Filters</Button></SheetTrigger>
        <SheetContent side="left"><SheetHeader><SheetTitle>Filters</SheetTitle></SheetHeader>
          <input aria-label="Search" /></SheetContent>
      </Sheet>
      <Popover>
        <PopoverTrigger asChild><Button variant="outline">Details</Button></PopoverTrigger>
        <PopoverContent><input aria-label="Width" /><button>Apply</button></PopoverContent>
      </Popover>
      <RadioGroup value={size} onValueChange={setSize} aria-label="Size">
        <RadioGroupItem value="s" aria-label="Small" />
        <RadioGroupItem value="m" aria-label="Medium" />
        <RadioGroupItem value="l" aria-label="Large" />
      </RadioGroup>
      <Toggle pressed={bold} onPressedChange={setBold} aria-label="Bold">B</Toggle>
      <Collapsible>
        <CollapsibleTrigger>More</CollapsibleTrigger>
        <CollapsibleContent>Hidden text</CollapsibleContent>
      </Collapsible>
      <DropdownMenu>
        <DropdownMenuTrigger>View</DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuCheckboxItem checked={grid} onCheckedChange={setGrid}>Grid</DropdownMenuCheckboxItem>
          <DropdownMenuRadioGroup value={sort} onValueChange={setSort}>
            <DropdownMenuRadioItem value="name">By name</DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="date">By date</DropdownMenuRadioItem>
          </DropdownMenuRadioGroup>
          <DropdownMenuSub>
            <DropdownMenuSubTrigger>Share</DropdownMenuSubTrigger>
            <DropdownMenuSubContent>
              <DropdownMenuItem onSelect={() => setDone("mail")}>Mail</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setDone("link")}>Link</DropdownMenuItem>
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        </DropdownMenuContent>
      </DropdownMenu>
      <output id="state">{size}|{String(bold)}|{String(grid)}|{sort}|{done}</output>
    </main>
  );
}
"""

ALL = ("\n".join(f'import * as M{index} from "{react_ui.PREFIX}{name}";' for index, name in enumerate(react_ui.COMPONENTS))
       + '\nimport { cn } from "@/lib/utils";\nexport default function App() { return <p id="ready">{cn("a", "a", '
         '{ b: true, c: false }, ["d"])}</p>; }\n')

FOCUSED = """(() => { const e = document.activeElement;
  return [e.getAttribute('role') || e.tagName.toLowerCase(), (e.getAttribute('aria-label') || e.textContent).trim()]; })()"""


def focused(page) -> list:
    return page.evaluate(FOCUSED)


def state(page) -> str:
    return page.text_content("#state")


def ready(page, errors):
    page.wait_for_selector("#state, #ready")
    assert errors == []
    assert page.evaluate("document.getElementById('carlegid-error').hidden")


def tab_to(page, role: str, name: str, limit: int = 40):
    for _ in range(limit):
        page.keyboard.press("Tab")
        if focused(page) == [role, name]:
            return
    raise AssertionError(f"Tab never reached {role} {name}; last {focused(page)}")


def test_form_fields_select_slider_and_tabs_by_keyboard(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": FORM}, "Form") as (page, errors):
        ready(page, errors)
        tab_to(page, "input", "")                                        # the name field (placeholder only)
        page.keyboard.press("Tab")
        assert focused(page) == ["checkbox", ""]
        page.keyboard.press("Enter")                                     # Enter does not toggle a checkbox
        assert page.get_attribute("[role=checkbox]", "aria-checked") == "false"
        page.keyboard.press("Space")
        assert page.get_attribute("[role=checkbox]", "aria-checked") == "true" and "|true|" in state(page)
        page.keyboard.press("Tab")
        assert focused(page) == ["switch", "Alerts"]
        page.keyboard.press("Space")
        assert page.get_attribute("[role=switch]", "aria-checked") == "false"
        page.keyboard.press("Tab")
        assert focused(page)[0] == "slider"
        thumb = page.locator("[role=slider]")
        assert page.evaluate("document.getElementById(document.querySelector('[role=slider]')"
                             ".getAttribute('aria-labelledby')).textContent") == "Volume"
        page.keyboard.press("ArrowRight")
        assert thumb.get_attribute("aria-valuenow") == "45" and state(page).endswith("|45")
        page.keyboard.press("Shift+ArrowLeft")
        assert thumb.get_attribute("aria-valuenow") == "35"
        page.keyboard.press("End")
        assert thumb.get_attribute("aria-valuenow") == "100"
        assert page.get_attribute("[role=progressbar]", "aria-valuenow") == "100"
        page.keyboard.press("Tab")
        assert focused(page) == ["combobox", "Plan"]
        assert page.text_content("[role=combobox]") == "Choose a plan"
        page.keyboard.press("Enter")
        page.wait_for_selector("[role=listbox]")
        assert page.get_attribute("[role=combobox]", "aria-expanded") == "true"
        assert focused(page) == ["option", "Free"]
        page.keyboard.press("ArrowDown")
        assert focused(page) == ["option", "Pro"]
        page.keyboard.press("Enter")
        assert page.locator("[role=listbox]").count() == 0 and focused(page) == ["combobox", "Plan"]
        assert page.text_content("[role=combobox]") == "Pro" and state(page).startswith("pro|")
        page.keyboard.press("ArrowDown")                                  # opens on the chosen one
        assert focused(page) == ["option", "Pro"]
        page.keyboard.press("t")                                          # typed letters
        assert focused(page) == ["option", "Team"]
        page.keyboard.press("Escape")                                     # closes without choosing
        assert page.locator("[role=listbox]").count() == 0 and focused(page) == ["combobox", "Plan"]
        assert state(page).startswith("pro|")

        tab_to(page, "tab", "One")
        assert page.evaluate("[...document.querySelectorAll('[role=tab]')].map(t => t.tabIndex)") == [0, -1, -1]
        page.keyboard.press("ArrowRight")
        assert focused(page) == ["tab", "Two"] and page.text_content("[role=tabpanel]") == "Second panel"
        assert page.get_attribute("[role=tabpanel]", "aria-labelledby") == page.get_attribute(
            "[role=tab][aria-selected=true]", "id")
        page.keyboard.press("ArrowRight")                                 # the disabled tab is skipped, wraps
        assert focused(page) == ["tab", "One"]
        page.keyboard.press("End")
        assert focused(page) == ["tab", "Two"]
        page.keyboard.press("Tab")
        assert focused(page) == ["tabpanel", "Second panel"]
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "First question"]
        page.keyboard.press("Enter")
        assert page.get_attribute("[aria-controls] >> text=First question", "aria-expanded") == "true"
        assert page.is_visible("text=First answer") and not page.is_visible("text=Second answer")
        page.keyboard.press("ArrowDown")
        assert focused(page) == ["button", "Second question"]
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.classList.contains('cui-scroll-viewport')")   # it scrolls
        assert errors == []


def test_dialog_menu_and_tooltip_by_keyboard(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": FORM}, "Form", locale="it-IT") as (page, errors):
        ready(page, errors)
        tab_to(page, "button", "Open dialog")
        assert page.get_attribute("text=Open dialog", "aria-haspopup") == "dialog"
        page.keyboard.press("Enter")
        dialog = page.locator("[role=dialog]")
        dialog.wait_for()
        assert dialog.get_attribute("aria-modal") == "true"
        assert page.evaluate("document.getElementById(document.querySelector('[role=dialog]')"
                             ".getAttribute('aria-labelledby')).textContent") == "Save changes"
        assert page.evaluate("document.getElementById(document.querySelector('[role=dialog]')"
                             ".getAttribute('aria-describedby')).textContent") == "They are kept in this page."
        assert page.evaluate("document.getElementById('root').inert") is True
        assert focused(page) == ["input", "Dialog field"]                 # focus moved in
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Save"]
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Chiudi"]                     # the Close label in Italian
        page.keyboard.press("Tab")
        assert focused(page) == ["input", "Dialog field"]                 # Tab stays inside
        page.keyboard.press("Shift+Tab")
        assert focused(page) == ["button", "Chiudi"]
        page.keyboard.press("Escape")
        assert dialog.count() == 0 and focused(page) == ["button", "Open dialog"]
        assert page.evaluate("document.getElementById('root').inert") is False
        page.keyboard.press("Enter")
        dialog.wait_for()
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")                                      # Save: the page's own handler
        assert state(page).split("|")[2] == "1"
        page.mouse.click(5, 5)                                            # a press outside closes it
        assert dialog.count() == 0

        tab_to(page, "button", "Menu")
        page.keyboard.press("ArrowDown")
        page.wait_for_selector("[role=menu]")
        assert focused(page) == ["menuitem", "Copy"]
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")                                  # Locked is disabled: skipped
        assert focused(page) == ["menuitem", "Delete"]
        page.keyboard.press("ArrowDown")                                  # wraps
        assert focused(page) == ["menuitem", "Copy"]
        page.keyboard.press("m")                                          # typed letter
        assert focused(page) == ["menuitem", "Move"]
        page.keyboard.press("Enter")
        assert page.locator("[role=menu]").count() == 0 and focused(page) == ["button", "Menu"]
        assert state(page).split("|")[1] == "move"
        page.keyboard.press("Enter")
        page.wait_for_selector("[role=menu]")
        page.keyboard.press("Escape")
        assert page.locator("[role=menu]").count() == 0 and focused(page) == ["button", "Menu"]

        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Help"]
        tip = page.locator("[role=tooltip]")
        tip.wait_for()
        assert tip.text_content() == "Help text"
        assert page.get_attribute("[aria-label=Help]", "aria-describedby") == tip.get_attribute("id")
        page.keyboard.press("Escape")
        assert tip.count() == 0
        assert errors == []


def test_overlays_and_groups_by_keyboard(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": OVERLAYS}, "Overlays") as (page, errors):
        ready(page, errors)
        tab_to(page, "button", "Delete all")
        page.keyboard.press("Enter")
        alert = page.locator("[role=alertdialog]")
        alert.wait_for()
        assert focused(page) == ["button", "Cancel"]                     # the safe choice first
        assert alert.locator(".cui-dialog-close").count() == 0
        page.mouse.click(5, 5)                                            # a press outside does not close it
        assert alert.count() == 1
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        assert alert.count() == 0 and state(page).endswith("|deleted") and focused(page) == ["button", "Delete all"]

        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        sheet = page.locator("[role=dialog].cui-sheet-left")
        sheet.wait_for()
        assert focused(page) == ["input", "Search"]
        page.keyboard.press("Escape")
        assert sheet.count() == 0 and focused(page) == ["button", "Filters"]

        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_selector(".cui-popover")
        assert focused(page) == ["input", "Width"]
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")                                        # past its last field: closed, back
        assert page.locator(".cui-popover").count() == 0 and focused(page) == ["button", "Details"]

        page.keyboard.press("Tab")
        assert focused(page) == ["radio", "Medium"]                       # one Tab stop: the chosen one
        page.keyboard.press("ArrowDown")
        assert focused(page) == ["radio", "Large"] and state(page).startswith("l|")
        page.keyboard.press("ArrowDown")                                  # wraps
        assert focused(page) == ["radio", "Small"] and state(page).startswith("s|")
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "Bold"]
        page.keyboard.press("Space")
        assert page.get_attribute("[aria-label=Bold]", "aria-pressed") == "true" and "|true|" in state(page)
        page.keyboard.press("Tab")
        assert focused(page) == ["button", "More"] and not page.is_visible("text=Hidden text")
        page.keyboard.press("Enter")
        assert page.is_visible("text=Hidden text") and page.get_attribute("text=More", "aria-expanded") == "true"

        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_selector("[role=menu]")
        assert focused(page) == ["menuitemcheckbox", "Grid"]
        assert page.get_attribute("[role=menuitemcheckbox]", "aria-checked") == "true"
        page.keyboard.press("Space")
        assert state(page).split("|")[2] == "false" and focused(page) == ["button", "View"]
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        assert focused(page) == ["menuitemradio", "By date"]
        page.keyboard.press("Enter")
        assert state(page).split("|")[3] == "date"
        page.keyboard.press("ArrowUp")                                    # opens on the last item
        assert focused(page) == ["menuitem", "Share"]
        page.keyboard.press("ArrowRight")
        page.wait_for_selector("[role=menu] >> text=Mail")
        assert focused(page) == ["menuitem", "Mail"] and page.locator("[role=menu]").count() == 2
        page.keyboard.press("ArrowLeft")
        assert focused(page) == ["menuitem", "Share"] and page.locator("[role=menu]").count() == 1
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        assert page.locator("[role=menu]").count() == 0 and state(page).endswith("|link")
        assert focused(page) == ["button", "View"]
        assert errors == []


def _background(page, selector: str) -> str:
    return page.evaluate(f"getComputedStyle(document.querySelector('{selector}')).backgroundColor")


def test_light_and_dark_follow_the_theme_and_a_light_only_tailwind_page_stays_light(tmp_path):
    plain = {"App.jsx": FORM}
    tailwind = {"App.jsx": FORM.replace('<Card className={cn("demo", saved > 0 && "saved")}>',
                                        '<Card className="p-4 mt-2 rounded-xl shadow-sm bg-white">')}
    layout_only = {"App.jsx": FORM.replace('<Card className={cn("demo", saved > 0 && "saved")}>',
                                           '<Card className="p-4 mt-2 rounded-xl shadow-sm">')}
    with opened(tmp_path / "themed", "react", layout_only, "Form", color_scheme="dark") as (page, errors):
        ready(page, errors)                       # Tailwind layout without colours of its own: follows the theme
        assert _background(page, ".cui-card") == "rgb(26, 26, 25)"
        assert page.evaluate("getComputedStyle(document.querySelector('.cui-card')).paddingTop") == "16px"   # p-4
    with opened(tmp_path / "dark", "react", plain, "Form", color_scheme="dark") as (page, errors):
        ready(page, errors)
        assert _background(page, ".cui-card") == "rgb(26, 26, 25)"       # --surface, dark
        assert _background(page, "[aria-label=Help]") == "rgb(43, 108, 196)"     # --accent-fill under white text
        page.evaluate("document.documentElement.setAttribute('data-theme', 'light')")    # the viewer's own theme
        assert _background(page, ".cui-card") == "rgb(252, 252, 251)"
    with opened(tmp_path / "pinned", "react", tailwind, "Form", color_scheme="dark") as (page, errors):
        ready(page, errors)
        assert _background(page, ".cui-card").startswith("rgb(2")          # its own white kept on a light page
        assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == "light"
        assert page.evaluate("getComputedStyle(document.querySelector('.cui-card')).paddingTop") == "16px"   # p-4


def test_every_module_exports_what_the_check_expects(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": ALL}, "All") as (page, errors):
        ready(page, errors)
        assert page.text_content("#ready") == "a b d"                     # cn: once each, conditions, arrays
        found = page.evaluate("Object.fromEntries(Object.entries(window.CarlEgidUI).filter(([k]) => k !== 'lib')"
                              ".map(([k, v]) => [k, Object.keys(v).sort()]))")
        expected = {name: sorted(names) for name, names in react_ui.COMPONENTS.items()}
        expected["utils"] = ["cn"]
        assert found == expected
        assert errors == []


def test_the_mouse_chooses_drags_and_hovers_too(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": FORM}, "Form") as (page, errors):
        ready(page, errors)
        page.click("[role=combobox]")
        page.click("[role=option] >> text=Team")
        assert state(page).startswith("team|") and page.locator("[role=listbox]").count() == 0
        page.click("[role=combobox]")
        page.click("[role=combobox]")                                     # the trigger closes it again
        assert page.locator("[role=listbox]").count() == 0
        box = page.locator(".cui-slider-track").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.4, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2, steps=4)
        page.mouse.up()
        assert page.get_attribute("[role=slider]", "aria-valuenow") == "80"
        page.hover("[aria-label=Help]")
        page.wait_for_selector("[role=tooltip]")
        page.mouse.move(2, 2)
        page.wait_for_selector("[role=tooltip]", state="detached")
        page.click("text=Menu")
        assert page.evaluate("document.activeElement.getAttribute('role')") == "menu"
        page.click("[role=menuitem] >> text=Delete")
        assert state(page).split("|")[1] == "delete"
        assert errors == []


NESTED = """import React, { useState } from "react";
import { Dialog, DialogTrigger, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
export default function App() {
  const [fruit, setFruit] = useState("");
  return (
    <Dialog>
      <DialogTrigger>Pick</DialogTrigger>
      <DialogContent>
        <DialogTitle>Fruit</DialogTitle>
        <Select value={fruit} onValueChange={setFruit}>
          <SelectTrigger aria-label="Fruit"><SelectValue placeholder="None" /></SelectTrigger>
          <SelectContent><SelectItem value="apple">Apple</SelectItem><SelectItem value="pear">Pear</SelectItem></SelectContent>
        </Select>
        <output id="state">{fruit}</output>
      </DialogContent>
    </Dialog>
  );
}
"""


def test_a_select_inside_a_dialog_closes_alone(tmp_path):
    with opened(tmp_path, "react", {"App.jsx": NESTED}, "Nested") as (page, errors):
        page.wait_for_selector("text=Pick")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.wait_for_selector("[role=dialog]")
        assert focused(page) == ["combobox", "Fruit"]
        page.keyboard.press("Enter")
        page.wait_for_selector("[role=listbox]")
        page.keyboard.press("Escape")                                     # the select closes, the dialog stays
        assert page.locator("[role=listbox]").count() == 0 and page.locator("[role=dialog]").count() == 1
        assert focused(page) == ["combobox", "Fruit"]
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Tab")                                        # Tab closes the list, focus stays put
        assert page.locator("[role=listbox]").count() == 0 and focused(page) == ["combobox", "Fruit"]
        page.keyboard.press("Space")
        page.click("[role=option] >> text=Pear")                          # a press in the list is not outside
        assert page.locator("[role=dialog]").count() == 1 and state(page) == "pear"
        page.keyboard.press("Escape")
        assert page.locator("[role=dialog]").count() == 0 and focused(page) == ["button", "Pick"]
        assert errors == []
