import React, { useState } from "react";
import { Info, Download, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { Slider } from "@/components/ui/slider";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider } from "@/components/ui/tooltip";
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { AlertDialog, AlertDialogTrigger, AlertDialogContent, AlertDialogHeader, AlertDialogTitle,
  AlertDialogDescription, AlertDialogFooter, AlertDialogCancel, AlertDialogAction } from "@/components/ui/alert-dialog";

const DEFAULTS = { name: "Garden club", about: "Seeds, tools and a shared calendar.", language: "en",
  digest: true, mentions: true, sounds: false, autosave: [5], density: "comfortable" };

export default function App() {
  const [settings, setSettings] = useState(DEFAULTS);
  const [note, setNote] = useState("");
  const set = (key) => (value) => { setSettings((now) => ({ ...now, [key]: value })); setNote(""); };

  return (
    <TooltipProvider>
      <main className="min-h-screen p-4 md:p-8">
        <Card className="max-w-2xl mx-auto">
          <CardHeader>
            <div className="flex items-center justify-between gap-4">
              <CardTitle>Workspace settings</CardTitle>
              {note && <Badge variant="secondary">{note}</Badge>}
            </div>
            <CardDescription>Every control here works with the keyboard alone.</CardDescription>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="general">
              <TabsList>
                <TabsTrigger value="general">General</TabsTrigger>
                <TabsTrigger value="notifications">Notifications</TabsTrigger>
                <TabsTrigger value="appearance">Appearance</TabsTrigger>
              </TabsList>
              <TabsContent value="general" className="space-y-4 pt-4">
                <div className="space-y-2">
                  <Label htmlFor="name">Name</Label>
                  <Input id="name" value={settings.name} onChange={(e) => set("name")(e.target.value)} />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="about">Description</Label>
                  <Textarea id="about" value={settings.about} onChange={(e) => set("about")(e.target.value)} />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="language">Language</Label>
                  <Select value={settings.language} onValueChange={set("language")}>
                    <SelectTrigger id="language"><SelectValue placeholder="Choose a language" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="en">English</SelectItem>
                      <SelectItem value="it">Italiano</SelectItem>
                      <SelectItem value="de">Deutsch</SelectItem>
                      <SelectItem value="es">Español</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <div className="flex items-center gap-2">
                    <Label htmlFor="autosave">Autosave every {settings.autosave[0]} minutes</Label>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button variant="ghost" size="icon" aria-label="About autosave"><Info /></Button>
                      </TooltipTrigger>
                      <TooltipContent>Changes are kept on this device between saves.</TooltipContent>
                    </Tooltip>
                  </div>
                  <Slider id="autosave" min={1} max={30} step={1} value={settings.autosave}
                    onValueChange={set("autosave")} />
                </div>
              </TabsContent>
              <TabsContent value="notifications" className="space-y-4 pt-4">
                {[["digest", "Weekly digest", "A summary every Monday morning."],
                  ["mentions", "Mentions", "When someone names this workspace."],
                  ["sounds", "Sounds", "A short chime for new messages."]].map(([key, title, text]) => (
                  <div key={key} className="flex items-center justify-between gap-4">
                    <div>
                      <Label htmlFor={key}>{title}</Label>
                      <p className="text-sm opacity-70">{text}</p>
                    </div>
                    <Switch id={key} checked={settings[key]} onCheckedChange={set(key)} />
                  </div>
                ))}
              </TabsContent>
              <TabsContent value="appearance" className="space-y-4 pt-4">
                <Label id="density-label">Density</Label>
                <RadioGroup value={settings.density} onValueChange={set("density")} aria-labelledby="density-label">
                  {["compact", "comfortable", "spacious"].map((value) => (
                    <div key={value} className="flex items-center gap-2">
                      <RadioGroupItem value={value} id={value} />
                      <Label htmlFor={value} className="capitalize">{value}</Label>
                    </div>
                  ))}
                </RadioGroup>
                <Separator />
                <div className="space-y-2">
                  <div className="flex justify-between text-sm"><span>Storage</span><span>3.2 of 5 GB</span></div>
                  <Progress value={64} aria-label="Storage used" />
                </div>
              </TabsContent>
            </Tabs>
          </CardContent>
          <CardFooter className="flex flex-wrap justify-between gap-2">
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button variant="outline"><RotateCcw /> Reset</Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>Reset every setting?</AlertDialogTitle>
                  <AlertDialogDescription>The name, notifications and appearance go back to their defaults.</AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                  <AlertDialogAction onClick={() => { setSettings(DEFAULTS); setNote("Reset"); }}>Reset</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
            <div className="flex gap-2">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="secondary"><Download /> Export</Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuLabel>Export as</DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onSelect={() => setNote("Copied as JSON")}>JSON</DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setNote("Copied as text")}>Plain text</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
              <Button onClick={() => setNote("Saved")}>Save</Button>
            </div>
          </CardFooter>
        </Card>
      </main>
    </TooltipProvider>
  );
}
