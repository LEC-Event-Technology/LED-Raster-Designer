<h1 align="center">LEC Pixel Map Server v1.7.3</h1>

<p align="center"><strong>Based on LED Raster Designer, and modified.</strong></p>

> [!IMPORTANT]
> **This is a fork, not the official LED Raster Designer.** It is a modified
> version of [LED Raster Designer](https://github.com/kman1898/LED-Raster-Designer)
> by kman1898, maintained by LEC Event Technology, and **its functionality is
> drastically different from the original**. The original's author did not make
> this version, does not endorse it and does not support it.
>
> **Looking for the original app?** Get it from
> [kman1898/LED-Raster-Designer](https://github.com/kman1898/LED-Raster-Designer/releases/latest).

## How this fork differs from the original

The original is a desktop app: one person opens one show in a browser on
their own computer and exports the paperwork by hand. This fork turns it into
a server that software can drive:

| | Original | This fork |
|---|---|---|
| **Who drives it** | A person in the editor | Claude or any MCP client as well, through an [MCP server](mcp_server/README.md) |
| **Shows** | One open show at a time | Many shows open at once in one hosted server |
| **Saving** | `.json` files you save yourself | The hosted server saves shows to a database, with earlier versions kept |
| **Exports** | Made in the page when you click Export | The hosted server also makes them itself, with no one at the editor |
| **Installers** | Mac and Windows releases | None: run it from source |

The wall editor described below comes from the original. The version number is
the original release this fork is built on.

We keep this fork public and free, in the spirit of the original project, and
share it under the same [license](#license).

---

<p align="center">
  <img src=".github/media/demo.gif" width="900" alt="A demo show in the wall editor, moving through the Pixel Map, Cabinet ID, Show Look, Data and Power views, with a processor dragged onto the wall">
</p>

LEC Pixel Map Server is a free tool for planning LED video walls for live events,
concerts, broadcast and installs. You lay out the cabinets, wire the data and
power, and it gives you the paperwork: pixel maps, wiring drawings, a pull
sheet and a full binder a crew can build from.

It runs on Mac and Windows, opens in your web browser, and works without
an internet connection.

**Who it's for:** LED techs, video engineers, crew chiefs and anyone who
has to get a wall from a design to a truck pack to a working screen.

---

## Run it

This fork has no installers of its own. The
[original's releases](https://github.com/kman1898/LED-Raster-Designer/releases/latest)
install the original app, without anything this fork adds.

You'll need **Python 3.11** from [python.org](https://www.python.org/downloads/)
(newer versions can't install every dependency). On Windows, check **Add Python
to PATH** during the install.

- **Mac, without building:** run `src/start.sh` in Terminal. It sets itself up
  the first time, then opens the editor in your browser.
- **Mac app:** open Terminal in the project folder and run `make mac`, then
  drag the app it builds to **Applications** and open it there. When macOS
  asks, allow it to access devices on your Local Network. `make clean` removes
  the build files.
- **Windows:** double-click **Build Windows.bat**, then open
  **LED Raster Designer App\LED Raster Designer.exe**. Run
  `Build Windows.bat clean` from Command Prompt to remove the build files.
- **Hosted server:** the settings are listed at the top of
  [src/serve_hosted.py](src/serve_hosted.py).

The app itself, its files and its log folder still carry the original's name.
The source is in `src/`.

### Using it from another computer

Anyone on the same network can use the app by opening `http://[your-ip]:8050`
in their browser. The exact address shows when the app starts.

---

## Your first wall

1. Click **Add Screen** and pick your cabinet from the catalog. Set how many
   cabinets wide and high the wall is.
2. The **Pixel Map** tab shows the layout your processor expects. Use
   **Show Look** to arrange the screens the way they sit on stage.
3. On the **Data** tab, click **Add Processor**, then drag its ports onto the
   wall. Pick a flow pattern or draw the runs by hand.
4. On the **Power** tab, click **+ Add distro** and drag its multis onto the
   wall. The amps on every leg add up as you go.
5. Open **File > Export Binder** for the drawing set, or **Export Pull Sheet**
   for the cable list.

Not sure where to start? **Help > Guides > Quick Start** walks through all
of this on a demo show, one step at a time, and puts your own project back
when you're done. **Help > Guides** also has a guide for each part of the
app: Pixel Map, Data, Power, Header/Footer and Curves, 3D and Output, IDM,
and Binder and Exports.

---

## What it does

### The views

<table>
  <tr>
    <td colspan="2"><img src=".github/media/pixel-map.png" alt="Pixel Map view of a demo show"><br><sub><b>Pixel Map</b>: the layout your processor expects</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src=".github/media/cabinet-id.png" alt="Cabinet ID view"><br><sub><b>Cabinet ID</b>: every cabinet numbered</sub></td>
    <td width="50%"><img src=".github/media/show-look.png" alt="Show Look view"><br><sub><b>Show Look</b>: the screens as they sit on stage</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src=".github/media/data.png" alt="Data view with ports wired across the wall"><br><sub><b>Data</b>: ports run across the wall to the processor</sub></td>
    <td width="50%"><img src=".github/media/power.png" alt="Power view with circuits and amps per leg"><br><sub><b>Power</b>: circuits, multis and the amps on every leg</sub></td>
  </tr>
</table>

| Tab | What it does |
|-----|-------------|
| **Pixel Map** | The layout your processor expects. Checkerboard and circle test patterns, cabinet borders, screen labels, blanks and half-tiles for non-rectangular walls. |
| **Cabinet ID** | Cabinet numbering in the style you choose (A1, 1,1, 01 and more). An id never leaves its cabinet. |
| **Show Look** | Rearrange the screens to match the stage. Pixel Map keeps the processor layout; Show Look drives the Data and Power views, so wiring and power maps read the way the show is built. |
| **Data** | Ports snaked across the wall in any of eight flow patterns or drawn by hand, wired to the processor, card and breakout box that carry them. |
| **Power** | Circuits across the wall the same way, wired to the distro and the multi that feed them, with the amps on every leg. |
| **Header/Footer** | The header and footer bars above and below each wall, laid by Auto from the sizes you stock or by hand, and counted on the pull sheet. Curve a wall with the bars you have and the app gives the angle to lock at every joint, or fold it at a 90 degree corner. |
| **3D** | Every Show Look screen on a stage, built from its cabinets with its Pixel Map on the front, curved and cornered as set. Move and turn screens by dragging, and export the stage as a picture or each screen as a 3D model. |
| **IDM Locator** | Find bad modules on the wall: mark them, point at them live on the wall output from the computer, a game controller or a phone, and check them off a swap list as they're replaced. |

### Screens

- A catalog of over 2,600 cabinets from 180 manufacturers, plus your own
  presets. The catalog updates itself from GitHub, and if a figure is wrong
  the app opens a pre-filled issue so it can be fixed.
- The screen keeps the panel you pick by name, and its half tiles and the
  pull sheet's panel count read from it. Type your own name for a custom
  panel.
- Put screens on as many **canvases** as you need, each with its own canvas size.
- **Group** screens built from different cabinet sizes and they act as one
  wall: one name, one set of totals, and runs that cross the seam.
- Blank cabinets and half tiles for walls that aren't rectangles.
- **Beaches** for the positions your show uses (SR, SL, upstage). The pull
  sheet and the binder follow their order.
- Image, logo and text layers, and multi-select to edit many screens at once.

### Data

- 62 processors from NovaStar, Brompton and Megapixel, with every figure
  taken from the maker's own specs.
- Drag ports, cards, breakout boxes or a whole processor onto a screen.
  Nothing is wired until you put it there, and a red flag on the tray counts
  what's still unattached.
- Redundancy is set in one place: whole processor, per card or per port. A
  backup processor is a single switch.
- Fiber to breakout boxes by the strand: TAC, MTP and opticalCON, with
  strands named by color.

### Power

- Build a distro from the outputs it really has: Socapex, L21-30, TRUE1,
  powerCON, Edison and CEE, on US or EU power. Start from a preset or build
  your own.
- Every circuit is checked against its breaker, and on US power the
  circuits are filled to 80% of it. You type the breaker size in a
  screen's Amperage box, and the amps you can use show beside it. Balance
  spreads the multis across the legs for you.
- Drag a multi onto the wall and the circuits it will feed light up with
  the amps they add before you let go. Share circuits through a 2fer or 3fer.

### Cables

- Cable lengths in feet or meters, per show.
- A cable sheet for every multi and card, with a length and connector per
  circuit or port. Snake data ports under one home run.
- Jumper lengths for every screen, with long jumpers measured and rounded up
  to stock lengths.
- Tell a show the cable lengths you stock and a long run reads as the pieces
  you'll pull, like 100'+25'.
- Every distro gets a power in cable, with its length and where it's powered from.

### Paperwork

Click the red **Export** button, or pick an export from the **File** menu.
Everything saves straight to a file, with no print dialogs.

| Export | What you get |
|--------|-------------|
| **PNG / PDF / PSD** | Any view, per canvas, Header/Footer included. One PNG per view, one PDF with a page per view, one PSD with a layer per screen, or with each screen's panels, borders, cabinet ids, data, power and name as separate layers in a group per screen. |
| **SVG** | Any view as vector artwork: labels as real text, cabinets and runs as shapes, grouped per screen and per element, with everything editable in a drawing program. |
| **Resolume XML** | Advanced Output screens, one per canvas, at its Canvas Size. |
| **OBJ** | Each screen as a 3D model in meters, bent and curved as it stands on the 3D stage, with every cabinet mapped to where it sits in its canvas, plus a PNG of the canvas's Pixel Map. |
| **3D PNG** | A picture of the stage as the 3D view draws it, from your view or a preset like Front or Top, at the view's size, HD, 4K or 8K. |
| **Pull Sheet** | A filled copy of the shop's pull-sheet workbook: one block per beach, multis with their home runs, TRUE1 or powerCON cables by length, Cat6 or etherCON data, power in cables, 2fers and 3fers, breakouts, snakes, extensions, barrels, jumpers and a count of your panels. File > Pull Sheet edits the list in the app first. |
| **Binder** | One PDF as numbered sheets: overview, a FACTS sheet with every screen's size, power and ports, a Power and a Data sheet per screen with the wall, its circuits, ports and cables, a Header/Footer sheet for each wall with bars, a Fiber page, a Cat snake page, a Network page with every processor's IP address, pull sheets and hardware. Tabloid by default, or Letter, ARCH C, ARCH D, A4, A3. Every sheet carries a border and a title block with your logo and a revision log. Check Wiring and each map gets a wiring sheet behind it, every run drawn port to socket, or pick Simple for just a Power Wiring and a Data Wiring sheet per screen to hand a stagehand. Real text in the PDF, so it is sharp and searchable. Right-click a screen for Export this screen. |

### Preferences

Set a default for nearly everything you create: wall, look, data, power,
distros, the binder and the pull sheet. A default only applies to what you
make next, so it never changes a show you already have.

### Keyboard shortcuts

**Help > Keyboard Shortcuts** lists them all. The ones you'll use first:

| Shortcut | What it does |
|----------|-------------|
| **Cmd/Ctrl + Z**, **Cmd/Ctrl + Shift + Z** | Undo, redo. Every action is covered, including tray and distro edits. |
| **Cmd/Ctrl + O**, **Cmd/Ctrl + S** | Open, save a project |
| **Option/Alt + S**, **Cmd/Ctrl + Option/Alt + S** | Export PNG, export PSD |
| **Cmd/Ctrl + C / V**, **Cmd/Ctrl + J** | Copy, paste, duplicate a layer |
| **Cmd/Ctrl + Shift + 1**, **Cmd/Ctrl + Shift + 2** | Fit to view, zoom to selection at 1:1 |
| **Space + drag**, **scroll wheel** | Pan, zoom |
| **Shift + drag a screen** | Move it (in Show Look, its stage position) |
| **Alt + click a cabinet**, **Alt + Shift + click** | Blank it, make it a half-tile |
| **Hold Alt on a run** | Light it; Alt-click takes that port or circuit over for hand redrawing |
| **Tab / Shift + Tab** | Next, previous port or circuit in custom mode |

### Projects

- Shows save as `.json` files you can keep anywhere. **File > Recent Files**
  gets you back to them.
- A show from any earlier version opens and is brought up to date.
- The app checks for new releases of the original and offers them from **Help**.
  Installing one gives you the original app, not this fork.

---

## Questions

**Does it need the internet?** No. It runs on your computer. When you're
online it checks for updates and refreshes the cabinet catalog.

**Is it really free?** Yes, including for paid shows. See [License](#license).

**Where are the logs?** **Help > Show Logs**. On a Mac they're also in
`~/Library/Logs/LED Raster Designer/`.

**Found a bug or want a feature?** Please don't send problems with this fork to
the original's author. If the bug is also in the
[original app](https://github.com/kman1898/LED-Raster-Designer/releases/latest),
report it [there](https://github.com/kman1898/LED-Raster-Designer/issues). For
anything this fork added or changed, open a [pull request](../../pulls) here.

---

## Use it from Claude (MCP)

`mcp_server/` holds an MCP server that lets Claude, or any MCP client, read
and edit the show open in the running app: add walls from the panel
library, move and resize screens, add processors. See
[mcp_server/README.md](mcp_server/README.md) to set it up.

---

## License

LEC Pixel Map Server is based on LED Raster Designer and has been modified. LED Raster Designer is copyright (c) 2026 kman1898.

Like the original, this fork is free to use for any lawful purpose, including paid shows and productions, and anything you make with it is yours. It is licensed under the LED Raster Designer License, a source-available license; see [LICENSE](LICENSE) for the full terms.

- You may not sell it, include it in paid software or a commercial product, or run it as a paid online service without a commercial license: contact kman1898@gmail.com.
- Forks are shared free, under the same license, say "Based on LED Raster Designer", and use a different name.
- Third-party components keep their own licenses; see [THIRD-PARTY-NOTICES](THIRD-PARTY-NOTICES).
