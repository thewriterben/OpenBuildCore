# OpenBuildCore

Tell it what you own. It tells you what you can build, and exactly what you're missing.

**Status:** pre-alpha. The matcher works, machines are modelled, and the project catalogue is ten entries deep.

## Try it

```
python scripts/advisor.py what-can-i-build
```

```
[BUILDABLE] Environmental monitor with local display  (env-monitor)
    ok   electronic/bme280                  <- 1x electronic/bme280
    ok   capability:gpio                    <- 1x boards/esp32-s3
    ok   make:desk-case                     78 x 52 x 24 mm, petg
           example-bench-fdm can make it - fits as modelled (78 x 52 x 24 mm)

[MISSING PARTS] Two-node sensor mesh  (two-node-mesh)
    ok   capability:gpio                    <- 2x boards/esp32-s3
    NEED capability:lora                    short 2 of 2 (have 0)
           consider boards/heltec-wifi-lora-32-v3 - heltec-wifi-lora-32-v3
           consider boards/lilygo-t-beam - lilygo-t-beam

[BLOCKED] Three battery soil-moisture nodes  (soil-moisture-nodes)
    NEED capability:analog_read             short 3 of 3 (have 0)
    NO   make:probe-stake                   24 x 18 x 260 mm, petg x3
           example-bench-fdm: does not fit: part 24 x 18 x 260 mm vs envelope
                              220 x 220 x 250 mm, in any axis-aligned orientation
           Not a shopping problem: no machine you own can make this, so it is
           absent from the shopping list.
```

**A missing part and an unmakeable part are different problems.** Short a LoRa
radio? Buy one. Need a 260 mm stake on a 220 mm bed? Nothing you can buy fixes
that. So made parts never reach the shopping list, and a result carries two
booleans rather than one — `buildable` is a shopping question, `makeable` is
about the machines in the room (ADR-0006). If you've declared no machines,
`makeable` is **null**: unknown, not "cannot".

Then buy the right things:

```
python scripts/advisor.py shopping-list
```

```
Shopping list (assuming you build them one at a time):

    2x  capability:lora
        unlocks: lora-relay, two-node-mesh
        e.g. boards/heltec-wifi-lora-32-v3 - heltec-wifi-lora-32-v3
```

`--simultaneous` if you want them all to exist at once — then the same list says **3x**, because shortfalls sum instead of parts being reused between builds. The basis is always stated, never assumed (ADR-0004). `--for a,b` shops for chosen projects only.

To see which project is nearest to built, `advisor.py what-should-i-build` ranks them all: ready ones first, then fewest lines missing, fewest units short and most of your inventory used, each line showing the values it was ranked by (ADR-0033). With a version 1 inventory a project that rests on an estimate gets a third line saying so; its place does not change (ADR-0035).

Also: `advisor.py inventory`, `advisor.py gaps <project-id>`, and `--json` on any command.

With a version 1 inventory (ADR-0015) every matcher answer says what it rests on (ADR-0020). An estimated count (weighed, read from a label, guessed from a picture) still satisfies a requirement, so `buildable` is as it was, but each entry of `allocated` carries `qty_estimated`, how many of its units rest on an estimate, and the result carries `rests_on_estimate`. Counted units are taken first, so units rest on an estimate only once a part's counted units run out across the project. The printed view says so under the line (`an estimate, not a count`) and under the project (`buildable if the estimates hold` when it is buildable, otherwise `some of the units it uses are an estimate, not a count`). A gap carries `probably_have`, the inferred parts that would meet it, and the printed view names them as `probably have ... (inferred, not counted)`: they are never allocated and never make a project buildable. A version 0 inventory gets none of these keys and prints what it always printed, and the shopping list and the sourcing files are the same either way.

### And as files a distributor's BOM upload takes

```
python scripts/advisor.py sourcing --for env-monitor-modules --as-of 2026-12-15 --max-age-days 90
```

The same list, with the source the manifest's author wrote down for each line and the date they checked it, or `NONE RECORDED` where they wrote none. `--file digikey-bom.csv` or `--file mouser-bom.csv` prints one upload file, to redirect into a file of your own; `--file shopping-list.csv` prints the whole list; `--json` returns all four. `--as-of` and `--max-age-days` are both required: a source's age is counted to the date you state, never to the clock, and one older than the age you state is flagged and left out of the upload files. Nothing is looked up and no price is held anywhere, so stock, price and lead time are the distributor's page to say on the day you upload (ADR-0012). **Whether either upload accepts its file has not been tried.**

### And whether you can actually make the parts

```
python scripts/machines.py can-print --size 40x30x12 --material petg --volume-mm3 9000
```

```
[CAN PRINT] Creality K2 Plus  (k2-plus)
    ok   fits as modelled (40.0 x 30.0 x 12.0 mm)
    time unknown: no measured throughput on this machine - print time requires slicing

[CAN PRINT] Example Bench FDM  (example-bench-fdm)
    ok   fits as modelled (40.0 x 30.0 x 12.0 mm)
    time ~0.6 h - pre-slicing triage only: bulk volume over one measured rate, ...

[CAN PRINT] Example Small FDM (synthetic)  (example-small-fdm)
    ok   fits as modelled (40.0 x 30.0 x 12.0 mm)
    time unknown: no measured throughput on this machine - print time requires slicing
```

The K2 fits it and still won't estimate a time, because those are separate
facts and only one of them has a source. Its envelope (350 × 350 × 350 mm) is
cited to Creality Print's own machine profile; nobody has timed a print on it.

That envelope was a `1×1×1` `TODO(source)` placeholder for a day, and every fit
check on the machine failed loudly during that time. That is the intended
behaviour of a placeholder: it blocks until a real source turns up, rather than
letting a number recalled from memory look like a measurement.

**Print time is never modelled.** A machine gets a time estimate only if its
record carries a throughput its owner measured and says how they measured it.
Everything else answers "requires slicing", because a volumetric guess is a
number with no provenance and would be read as a measurement (ADR-0005).

Fit is tried in all six axis-aligned orientations and the one that works is
named — a part that fails flat often fits stood on end. `machines.py list`
shows what you own.

A part that fits in none of the six is still refused, and is told how many
pieces it would be cut into:

```
python scripts/machines.py can-print --size 240x240x10 --material pla
```

```
[CANNOT] Example Bench FDM  (example-bench-fdm)
    NO   does not fit: part 240.0 x 240.0 x 10.0 mm vs envelope 220 x 220 x 250 mm, in any axis-aligned orientation
    split 2 piece(s): 2 x 1 x 1 along bed x, y, z, part rotated (part x -> bed x, part z -> bed y, part y -> bed z)
          a count, not a cut plan: straight cuts on a grid, every piece printed in the same orientation, nothing added for joints. Where the cuts go, and whether the part may be cut at all, is the design's question.
```

The count is made in the orientation that needs the fewest pieces: this plate
is four pieces lying flat and two stood on edge. It is not a way to print the
part, so the answer stays `CANNOT` (ADR-0011).

### What the printer measures true, and what fits

```
python scripts/machines.py fit --machine k2-plus --material pla --nozzle-mm 0.4 --layer-mm 0.2 --orientation xy
```

A version 1 machine record (ADR-0011) carries two more measured things. `skew`,
inside `axis_calibration`, is how far a plane's two axes are off square, with
its date, its method and the firmware profile that corrects it. `fit` is the
printer fit record: per material, nozzle, layer height and print orientation,
an offset for outer and for inner features and a clearance for press, snug,
sliding and loose fits, each with how it was measured, when, and its last
valid day.

Every fit number has three possible answers, and they are kept apart:
**unmeasured** (which is not a clearance of zero), **valid**, and **expired**.
An expired number is never handed back as a value. No fit has been measured
on any machine in the example file, so the command above says so and exits 1.

### Judging an actual design, not a typed guess

```
python scripts/machines.py can-print --from-sidecar <run>.provenance.json --material petg
```

```
Part from scan-cradle/0.1 artifact sha256:e8401edf6cd1 (odc/provenance/0.2)
  39.6 x 51.6 x 7.03 mm, 9773.28 mm3, voxel 0.30 mm
```

Size and volume come from [OpenDesignCore](https://github.com/thewriterben/OpenDesignCore)'s
provenance record (`artifact.bbox_mm`, `volume_cubic_mm` — its ADR-0010), so the
verdict is about the geometry that will be printed, the time path gets a volume
nobody typed, and the answer names the artifact hash it judged.

**The peers meet at the provenance record, not at an API.** OpenBuildCore
imports nothing from OpenDesignCore; it reads a file that already had to exist.

A record too old to carry those fields is refused with its schema named, rather
than falling back to the part *envelope* — that is the thing that goes inside
the enclosure, not the thing that gets printed, and using it would be wrong by
twice the clearance plus twice the wall while looking entirely plausible.

### One build, before you buy or print anything

```
python scripts/plan_build.py env-monitor-modules --as-of 2026-12-16 --max-age-days 90
```

```
env-monitor-modules: Environment monitor from modules
  refusal list: ...\ProjectBINGO\v3\specs\REFUSAL-CATEGORIES.md  sha256 708a9d735975363112ea8b7776cac06d8f302560907a1760443e2a087b178c45
  declares: none (by the catalogue)
  parts: MISSING PARTS
    to buy: 1x boards/adafruit-qtpy-esp32s3  no source recorded
    to buy: 1x electronic/adafruit-2652-bme280-stemma-qt  adafruit (checked 2026-12-13, fresh)
    to buy: 1x electronic/lead-jst-sh-1.0-4pin  adafruit (checked 2026-12-13, fresh), sparkfun (checked 2026-12-13, fresh)
    to buy: 1x electronic/adafruit-326-oled-128x64-stemma-qt  adafruit (checked 2026-12-13, fresh)
  tools: usb-data-cable
  skills: plug-connectors
  print time: nothing_to_make: the manifest names no part to print or make
  filament mass: nothing_to_make: the manifest names no part to print or make
  hazards: level low; project: electrical (low)
    step 5: electrical (low): Connect the board to a computer with a USB cable that carries data, not a charge-only cable.
```

That is `plan-build` (ADR-0014): one project as a preview. It joins what the commands above answer (what the build needs, what you hold, what to buy and where its author last saw it) with what the manifest records about the build itself: the tools and skills it names, and every step that carries a hazard. `--json` gives the whole preview as data. It is a read: it writes no file and changes no inventory. The MCP server gives the same preview of a catalogue project as its `plan_build` tool (`obc_mcp/README.md`).

What a manifest does not record, the preview says it does not record, with the reason. It never estimates. For a part you print, the time and the filament mass are both `not_recorded` today, because print time comes from slicing a part for one machine (ADR-0005) and no manifest carries a slice record. A version 0 manifest has no steps, hazards, tools or skills, and its preview says "not recorded", which is not "none".

The preview is also where a project's declared refusal categories are checked. The list is [ProjectBINGO](https://github.com/thewriterben/ProjectBINGO)'s, in `v3/specs/REFUSAL-CATEGORIES.md`. No copy of it is kept here: the file is read on every run from a ProjectBINGO checkout beside this repository (or from `--spec <file>`), and the preview shows its hash. A preview is **declined**, with the reason in the result and exit code 1, when:

- the list cannot be read, or its table is not in the form expected. This declines every project; the check is never skipped;
- the project declares a category the list refuses network-wide;
- the project declares an id that is neither on the list nor `none`, such as a misspelling of one that is;
- the manifest does not pass `validate.py`;
- the manifest declares nothing and is not from this catalogue. `--manifest <file>` previews a manifest from anywhere else, and that file needs its own `policy_categories`: the ones that apply, or `["none"]`. Its `trust` field is not believed.

A category that is on the list but not refused network-wide is shown with the list's own stance, and the preview goes ahead. Those stances say which node of a network takes a job, and a preview on your own bench has no node to ask (ADR-0014).

### Swapping a part for one of its alternates

```
python scripts/swap_part.py env-monitor-modules U2 electronic/sparkfun-15440-bme280-qwiic > swapped/env-monitor-modules.json
```

prints the manifest with U2's part swapped for the alternate (ADR-0025). The old part takes the alternate's place among the line's alternates, the line's distributor hints are dropped, each wire end on U2 moves to the alternate's pin with a shared function (`SDI` to `SDA`), and, when the line is not optional, its count in `requires` moves with the part. A wired pin that does not map to exactly one pin refuses the swap, with every such pin listed. Nothing is written but what you redirect; keep the file named after the manifest's id, which the validator requires, and `plan_build --manifest` declines the printed file until it declares its own `policy_categories`.

To preview the build with the alternate instead of keeping a file,

```
python scripts/plan_build.py env-monitor-modules --swap U2=electronic/sparkfun-15440-bme280-qwiic --as-of 2026-12-19 --max-age-days 90
```

previews the catalogue project swapped the same way, with nothing written (ADR-0026). It is still the catalogue's project, so it declares what the shipped one declares, and the preview says under its title that the steps, hazards, tools and skills are the ones written for the project as shipped. A swap that `swap_part.py` would refuse declines the preview, with its reasons. The MCP tool `plan_build` takes the same swap as its optional `swap` argument (ADR-0027).

Every preview ends with the wiring: each wire's net and both ends, and how many ends were checked against a pin list in the part's record and how many were not, naming each part without one (ADR-0028). A board's record may list its pins too, and say that the list leaves some out: an end such a list does not name is not refused, and is counted and named apart from the other two (ADR-0042). The one name such a list refuses is a listed name in another case, such as `gnd` for `GND`. A board's list is read for its names, and for each pad's voltage in the voltage check below (ADR-0043). A pin's function is read from a module's record alone, so the I2C checks below name a board as not read. A swapped preview's wiring is the swapped manifest's, and under the title it lists where each of the line's wired pins went (`SDI -> SDA`).

A swapped preview also names the steps to re-read: those whose parts name the swapped ref, whose text was written for the part the project shipped with and is not rewritten (ADR-0029). Swapping U2 of `env-monitor-modules` names steps 1, 3 and 4.

It also names the project's printed parts, which a swap does not change. `env-monitor-modules` names none, so its swapped preview says that no case follows the swap (ADR-0031).

Under the pins it gives each moved pin's voltage range on the old part and on the alternate, from the domains in their records, and flags a pin whose new range does not hold all of the old one as narrower, telling you to check the supply fits it (ADR-0032). Swapping U2 flags `VIN`, `SDI` and `SCK`: 3 to 5 V on the Adafruit board, 1.8 to 3.6 V on the SparkFun one. The flag refuses nothing, since the voltage the board feeds is not in any record; `swap_part.py` prints the same flags on stderr.

Before the wiring, the preview lists each I2C bus: a net with a wired pin whose record gives it the I2C data function, each module on it with the addresses its record says it can answer on and the default, the one a bus scan should find with nothing strapped, in hex (ADR-0034). A pair of modules with the same default is flagged `clash`; a pair whose defaults differ, or where one is not stated, but whose addresses overlap, `could clash`, since strapping one could make them collide. A part on the bus whose record lists no module pins, such as the board, is named as not read. A flag refuses nothing: which address a module is strapped to is in no record. Each module's clock pin is checked too (ADR-0036), against the other modules' and the data nets, not the board's, whose pins are not read for their function: a bus where no net is common to all its modules' wired clocks is flagged `split`, a module with no clock pin on a wire `not wired`, and a clock on a bus's data net, as with SDA and SCL swapped on some of the modules, `on a data net`, with the modules whose data is there. A swap on every module of a bus is usually not seen, and a module whose record lists no clock pin is never flagged. A module with an address-select pin on a wire, whatever the pin's other functions, has its default withdrawn (ADR-0038): the text view prints it, where the record states one, as one that may not hold and names the pin and its nets, without reading a level from a net's name, and a pair with the same default that includes it is flagged `could clash`, not `clash`. `env-monitor-modules` has U2 at 0x77 and U3 at 0x3D on `SDA1`, with no clash and neither's address pin on a wire; the board U1 is not read.

After the I2C block, the preview checks each net's voltage (ADR-0037): each pin on a net whose record gives it a voltage domain carries that range, and the net carries `shared`, the range they all hold. A net whose pins hold no voltage in common is flagged `no shared voltage` and gets a line in the text view; nothing else of the block is printed. A pin with no domain, such as ground, and a part whose record lists no pins are named and not judged.

A board's pad is on its net with what the board's record says it carries (ADR-0043): one figure, as a 5 V pad has, or a range. It is listed under `pads`, with its `nominal_v` or its `range`, and is never part of `pins` or `shared`: what a pad carries is not a range a pin works at, and a figure has no tolerance. A pad that holds no voltage of the range the pins share is flagged `pad voltage outside range`: a figure outside that range, or a pad's range wholly outside it. Pads on one net that carry no voltage in common, as two figures that are not equal, are flagged `pad voltages differ`. Each gets a line in the text view. The ends of a range are in it. A figure inside the shared range is not flagged, and neither is a pad's range that the shared range holds only in part. Neither is a finding that the pad fits: nobody stated how far a pad's voltage is from its figure, or whether a pad's range is what it puts out or what it accepts. A pad whose record states no voltage, which is most of them, and a pad that a board's list does not name are named under `not_stated` and not judged; nothing is taken from a pad's name, so a pad named `3V3` with no domain is not read as 3.3 V. A board with no pad list is not read, so what it feeds a net is not checked. A net carries one flag: `no shared voltage` where its pins hold no voltage in common, then `pad voltages differ`, then `pad voltage outside range`. A flag refuses nothing. `env-monitor-modules` shares 3 to 5 V on `3V3`, `SDA1` and `SCL1`, with no flag.

The wiring block also carries `diagram`, the wires drawn as Mermaid flowchart text: one box per wired ref, labelled with the part it names, one line per wire with its net and both pins, dotted where an end is not checked against a pin list (ADR-0030). A swapped preview's diagram is drawn from the swapped wiring, so its box names the alternate.

What to buy follows a swap too, through the MCP server (ADR-0041): its `gaps`, `shopping_list` and `sourcing_export` take the same `swap` and answer for the project with that part swapped, one project at a time, and each answer says what was swapped. The alternate comes with no source, since the swap dropped the line's hints. `scripts/advisor.py` takes it as `--swap` for its `gaps`, `shopping-list` and `sourcing` commands, and gives the same answers:

```
python scripts/advisor.py gaps env-monitor-modules --swap U2=electronic/sparkfun-15440-bme280-qwiic
python scripts/advisor.py shopping-list --for env-monitor-modules --swap U2=electronic/sparkfun-15440-bme280-qwiic
python scripts/advisor.py sourcing --for env-monitor-modules --swap U2=electronic/sparkfun-15440-bme280-qwiic --as-of 2026-12-15 --max-age-days 90
```

The readable text of `gaps` and `shopping-list` starts with a line that says what was swapped, the order text of `sourcing` has that line among its opening lines, and `--json` carries it as `swap`. With a swap, `shopping-list` and `sourcing` need `--for` to name exactly one project. A swap that cannot be made, one that comes with `--for` left out or naming several projects, and `--swap` on `what-can-i-build`, `what-should-i-build` or `inventory` each stop the command with the reason and exit code 2: no answer for the projects as shipped is printed in its place.

### The assembly steps, in order

```
python scripts/build_steps.py env-monitor-modules
```

```
env-monitor-modules: Environment monitor from modules
  refusal list: ...\ProjectBINGO\v3\specs\REFUSAL-CATEGORIES.md  sha256 708a9d735975363112ea8b7776cac06d8f302560907a1760443e2a087b178c45
  manifest: sha256 c71a5e0aff710be030a5a84c1cd3b1be646b96e6637e2cc04527e0a7e7627ebd (SHA-256 of the manifest file's own bytes)
  build record: project env-monitor-modules/c71a5e0aff71
  tools: usb-data-cable
  hazards: level low; project: electrical (low)
  step 1 (step-1 in a build record): Lay out the board, the sensor breakout and one four-way lead, and check that all three are here.
    part U1: 1 x adafruit-qtpy-esp32s3 (boards/adafruit-qtpy-esp32s3), controller
    ...
    check: presence, passes: user-confirms
    hazards: none
    none named: tools, pictures, check.against
```

That is `build-steps` (ADR-0040): every step of one project, each with its parts by name, its tools, its pictures, its check, the range when the check is a meter reading, and its hazards. `--json` gives the same as data, and the MCP server gives it as its `build_steps` tool. It takes no date and reads neither your inventory nor your machines, because a step does not depend on what you own.

A project the preview declines gets no steps, for the same reasons and with the same exit code, 1. A request it cannot read gives exit code 2. Where the manifest leaves a step's parts, tools, pictures or what its check is held against null, the step's `none named` line says so: nobody has written it down, which is not to say that none is needed. A version 0 manifest has no steps, and the answer says that they are not recorded.

The `manifest` and `build record` lines are for the record Oh-Ben-Claw keeps of a build. It is opened with the manifest's SHA-256 and with a project name that ends in a version. A manifest has no version, so the name ends in the first 12 characters of the hash and changes when the file does. `step-1`, `step-2` and so on are the steps' names in that record.

`--swap U2=electronic/sparkfun-15440-bme280-qwiic` gives the steps with the alternate, as it previews the build with it. Each step whose parts name U2 then says which part its text was written for; the text is not changed. The hash is still the shipped file's, so the hash does not show the swap: Oh-Ben-Claw's build record keeps the swap it was opened with.

### Your own records, in one folder

Everything above read `example/`, and said so on stderr: `note: reading example data, not a user's store`. Your own machines and inventory live in a **store**: one folder, named by the environment variable `OBC_STORE` (ADR-0013).

```
python scripts/store.py init <folder>            # an empty, valid store; the folder must be new or empty
python scripts/store.py copy-example-machine example-small-fdm --measurements drop --store <folder>
python scripts/store.py export <archive.zip> --store <folder>
python scripts/store.py restore <archive.zip> <another-folder>
```

`init` writes a marker (`store.json`) and an inventory with no items, at version 1, so a new store takes a proposal (ADR-0018). It copies nothing from `example/`: a new store owns no parts and declares no machines. `copy-example-machine` is the one way a shipped record gets in, and it makes you say whether that record's measurements come with it (`keep`) or are left unmeasured (`drop`), because a measured calibration describes one particular machine.

With `OBC_STORE` set, `advisor.py`, `machines.py`, `validate.py` and the MCP server read `machines.json` and `inventory.json` from that folder, and `export` and `copy-example-machine` need no `--store`. A store that is not where `OBC_STORE` says is refused; it is never answered from the example. `OBC_MACHINES` and `OBC_INVENTORY` still name one file each when no store is configured, and either of them set beside `OBC_STORE` is refused.

`export` writes every file in the store to one zip with `export-list.json`, a list of each file's size and SHA-256. `restore` rebuilds the store in a new or empty folder and refuses, before writing anything: an entry whose path would leave the folder (an absolute path, `..`, a drive letter), a file the list does not name, and a file that does not match its hash. The list shows damage; it is not a signature.

### A change to the inventory, before anyone confirms it

```
python scripts/proposal.py example/inventory-proposal.v1.json --inventory example/inventory.v1.json
```

```
Proposal example-proposal, made 2026-12-18T00:00:00Z by example
Over inventory.v1.json (sha256 87e26f0adf7a): 7 line(s) now, 7 after
1 to add, 1 to change, 1 to remove
Note: An example. It is made against example/inventory.v1.json, and `python scripts/proposal.py example/inventory-proposal.v1.json --inventory example/inventory.v1.json` shows what it would do.

add bme280-spare
  why: A second BME280 breakout, found in the parts drawer and counted.
  electronic/bme280, 1 (counted-by-user), confirmed_by_user

change r-0603-bin
  why: The bin was counted by hand; the weighed figure was an estimate.
  quantity: {"count": 100, "method": "weighed"}
            becomes {"count": 82, "method": "counted-by-user"}
  history: null
           becomes [{"at": "2026-12-18T00:00:00Z", "what": "Counted by hand: 82."}]
  note: "A bin of loose resistors: the count is an estimate."
        becomes "A bin of loose resistors, counted by hand."

remove raspberry-pi-4
  why: The board was given away.
  boards/raspberry-pi-4, 1 (counted-by-user), confirmed_by_user

Held, before and after:
  boards/raspberry-pi-4        owned 1 -> 0
  electronic/bme280            owned 1 -> 2
  electronic/r-0603            owned 100 -> 82

This is a preview. Nothing was written. To apply it to the inventory in the store, confirm it by this proposal file's SHA-256:
  python scripts/apply_proposal.py apply <proposal file> --confirm f35f6090ce58ae269ca8b0802e2a302ead69a2690277108f159640daa5284613
```

That is an inventory proposal (ADR-0016): a file of changes to one version 1 inventory, each an `add`, a `change` or a `remove` of one line with a reason, and each added or changed line written whole with the evidence it rests on. The preview shows what the proposal would do and writes nothing; its last line is the command that applies it, which the next section covers. `--json` gives the preview as data, with the whole line before and after each change and what would be held after.

A proposal names the inventory file it was made against by the SHA-256 of the file's bytes. If the file has changed in any way since and still passes the validator, the preview refuses the proposal as out of date, and the proposal is made again. A preview is also refused when the inventory is not a valid version 1 file, when the proposal does not pass the validator, when a line the proposal carries would be refused in an inventory, when an add names a line that is there or a change or a remove names one that is not, when a change changes nothing, and when a change drops or alters the history a line already has. The text of a raw value (what a label or a decoder said) is never shown; its length and hash are.

### Applying a proposal, and undoing it

An apply replaces one file: the inventory in the store `OBC_STORE` names, which must already be a version 1 inventory. It never writes the example, a file named by `OBC_INVENTORY`, or a version 0 inventory, and nothing turns a version 0 file into a version 1 one. A new store starts with an empty version 1 inventory (ADR-0018); a store made before then started with a version 0 one. The example proposal was made against `example/inventory.v1.json`, so to try it, copy that file into a new store first:

```
python scripts/store.py init <folder>
cp example/inventory.v1.json <folder>/inventory.json
# set OBC_STORE to the folder's full path
python scripts/proposal.py example/inventory-proposal.v1.json --inventory <folder>/inventory.json
python scripts/apply_proposal.py apply example/inventory-proposal.v1.json --confirm f35f6090ce58ae269ca8b0802e2a302ead69a2690277108f159640daa5284613
```

```
Applied proposal example-proposal to inventory.json in the store: 1 added, 1 changed, 1 removed.
7 line(s) before, 7 now.

Held, before and after:
  boards/raspberry-pi-4        owned 1 -> 0
  electronic/bme280            owned 1 -> 2
  electronic/r-0603            owned 100 -> 82

The inventory before: sha256 87e26f0adf7add2b559458c0e4c615f71b53b4b4bc681d2b0209569af1d0c19e
The inventory now:    sha256 edffc77502db129e842c710fc9ee5355ed45135b2bba9a1d0e1db8cb33dc03ea
Kept in applied/1: the proposal as it was confirmed, the inventory as it was, and the record.
To see what an undo would put back: python scripts/apply_proposal.py undo
```

The confirmation is the SHA-256 of the proposal file, which the preview prints, so what is applied is the very file that was previewed (ADR-0017). A proposal is applied whole: to leave a change out, make the proposal again and preview it again, and the new file has a new hash. Before anything is written the preview's check is made again, and the apply is refused when the confirmation is not the file's hash, when the proposal no longer fits the inventory, or when the inventory or the proposal file changes while it runs. The new inventory is written beside the old one as `inventory.json.new`, read back, and moved over it, so the file is at every moment the old inventory or the new one. It is written as JSON indented by two spaces. Each apply keeps, in a new numbered folder under `applied/`, the proposal as it was confirmed, the inventory as it was (its bytes, unchanged), and last `record.json`, which names both by their hashes.

`python scripts/apply_proposal.py undo` shows what an undo would put back, and writes nothing:

```
Undo of applied/1: proposal example-proposal (sha256 f35f6090ce58ae269ca8b0802e2a302ead69a2690277108f159640daa5284613), applied 2026-12-18T22:36:58Z.
It puts back inventory.json as it was before that apply: 7 line(s) now, 7 after.

Held, before and after:
  boards/raspberry-pi-4        owned 0 -> 1
  electronic/bme280            owned 2 -> 1
  electronic/r-0603            owned 82 -> 100

This shows an undo. Nothing was written. To make it, confirm it by the SHA-256 of the inventory as it is now:
  python scripts/apply_proposal.py undo --confirm edffc77502db129e842c710fc9ee5355ed45135b2bba9a1d0e1db8cb33dc03ea
```

With `--confirm`, the undo writes the kept copy back by the same route, byte for byte, and marks the folder with `undone.json`. It takes the latest apply not yet undone, so undoes go back one apply at a time, newest first. It is refused when the inventory has changed since that apply, because putting the old one back would throw that change away.

A refused apply or undo exits 1 and leaves the inventory as it was; what it made on the way is removed again, and anything that cannot be removed is named first. Exit 2 means the settings name no store to write in, or that the inventory was replaced and the record, or the undo's mark, could not be written; the message says what the inventory now is and what to write or move. The latest folder in `applied/` without its record, anything in `applied/` that is not a numbered folder an apply made, and an `inventory.json.new` left by a run that stopped each stop every apply and every confirmed undo until a person has looked. There is no MCP tool for this: a person runs an apply at the command line.

### Typing what changed

After counting a drawer or using parts up, a person writes down what changed, one change to a line, and `scripts/make_proposal.py` makes the proposal from it, so nobody writes the JSON by hand (ADR-0019). `example/inventory-lines.txt` holds three such lines, against `example/inventory.v1.json`:

```
add    | electronic/sht31 | 2 | | drawer 3 | two breakouts, still sealed
count  | r-0603-bin | 82
remove | raspberry-pi-4 | lent out
```

```
python scripts/make_proposal.py example/inventory-lines.txt --inventory example/inventory.v1.json --made-at 2026-12-18T15:00:00Z --made-by example --out typed.json
```

```
Wrote proposal typed-97d03969fc6a to typed.json: 1 to add, 1 to change, 1 to remove.
Nothing in the store was written. To see what the proposal would do, preview it:
  python scripts/proposal.py typed.json --inventory example/inventory.v1.json
```

```
Proposal typed-97d03969fc6a, made 2026-12-18T15:00:00Z by example
Over inventory.v1.json (sha256 87e26f0adf7a): 7 line(s) now, 7 after
1 to add, 1 to change, 1 to remove

add sht31-1
  why: Counted by hand: 2.
  electronic/sht31, 2 (counted-by-user), confirmed_by_user, at drawer 3
  note: two breakouts, still sealed

change r-0603-bin
  why: Counted by hand: 82.
  quantity: {"count": 100, "method": "weighed"}
            becomes {"count": 82, "method": "counted-by-user"}
  history: null
           becomes [{"at": "2026-12-18T15:00:00Z", "what": "Counted by hand: 82."}]

remove raspberry-pi-4
  why: lent out
  boards/raspberry-pi-4, 1 (counted-by-user), confirmed_by_user

Held, before and after:
  boards/raspberry-pi-4        owned 1 -> 0
  electronic/r-0603            owned 100 -> 82
  electronic/sht31             owned 0 -> 2

This is a preview. Nothing was written. To apply it to the inventory in the store, confirm it by this proposal file's SHA-256:
  python scripts/apply_proposal.py apply <proposal file> --confirm d7fd694e381e5e997f5a7c5143f61d5f09707748e16f7b71143e0739015b7dc7
```

`add | <part id> | <count> | <empty, or bin> | <location> | <note>` adds a line of a part in the parts registry: how many were counted, `bin` when they are loose in a container, where they are, and a note on the line. `count | <item_id> | <count> | <reason>` sets how many a held line holds; the count goes into the line's history at `--made-at`, and the rest of the line stays as it was. `remove | <item_id> | <reason>` takes a held line off. Fields are split at `|`; the fields after the count (for a remove, after the item_id) may be left empty or left off, and a line starting with `#` is a comment. A count is the whole number counted, in digits, from 1 to 1,000,000: an estimate such as `about 80` is refused, because version 1 has no count method for a person's estimate. Each line is a person's word, so a line added is `confirmed_by_user`, its count is `counted-by-user`, and it carries no evidence. An add of a part the inventory already holds at the same place is refused, with the `count` line to write instead: it is most likely a recount, and taken as an add it would double what is held. So is an add of a part that a line above adds at the same place; the two are written as one line. At another place an add is a line of its own. One proposal changes a line once and holds at most 200 changes.

The time and the name are given on the command line, and the clock is never read. A new line's `item_id` is made from its part id and the first number free (`sht31-1` above), and the proposal's id from its content, so the same lines, inventory, time, name and `--note` make the same file, byte for byte. The maker writes `--out` and nothing else; that file must not be there yet, and must not be in a store: not in any folder, at any depth, that holds a store's marker, `store.json`, and not in the folder `OBC_STORE` names. If the folder it would be in, or a folder above that, cannot be looked at, the file is refused too, since that folder might be a store. A proposal reaches a store only through an apply. No hash is printed: the hash to apply with comes from the preview, after a person has read what the proposal would do. Exit 0 means the proposal was written. Exit 1 means it was refused, and a problem in a typed line names the line it is on. A refused run leaves no file, unless its write failed part way and the part written could not be removed; the message then names that file. Exit 2 means the inventory cannot be named.

## How it works

- **Inventory** (`example/inventory.json`) is a list of `part_id` + `qty`. Every id must exist in [OpenPartsCore](https://github.com/thewriterben/OpenPartsCore) — inventory that can't be resolved is refused rather than half-understood.
  - **Version 1** (`example/inventory.v1.json`, `schema/inventory.v1.schema.json`, ADR-0015) is read beside version 0. Each line has its own `item_id` and says how its part was identified: `decoded_label`, `inferred` or `confirmed_by_user`. A line may instead name no part and list what it might be. `quantity` is a count beside the method that arrived at it, so an estimate says it is one. A line can carry evidence (what was scanned, by which decoder, and what it read) and a history. `advisor.py inventory` shows what you own, what you probably have (`inferred` lines, never counted as owned) and what is unidentified; with `--json` it prints what you own and says on stderr how many other lines there are. A new store starts with an empty version 1 inventory (ADR-0018), and nothing turns a version 0 file into a version 1 one. A change to a version 1 inventory is written as a proposal (`example/inventory-proposal.v1.json`, `schema/inventory-proposal.v1.schema.json`, ADR-0016), previewed with `scripts/proposal.py`, and applied to the version 1 inventory in a store with `scripts/apply_proposal.py` (ADR-0017), the one thing that changes an inventory in a store.
- **Projects** (`data/projects/*.json`) declare requirements as exactly one of three kinds: a specific `part_id`, a `capability` any part may provide, or a `make` — a part you fabricate rather than buy, carrying a size and a material. The third fails differently from the other two, so it is reported separately and never enters the shopping list (ADR-0006).
- **Version 1 projects** (ADR-0008) are read the same way, with three additions (ADR-0009). A part may be met by an alternate the bill of materials allows. An optional line is reported but never holds a build up. The filament the printed parts need is listed by material class and matched to spools by their OpenPartsCore identity. How much filament a print takes is not estimated yet, so a spool in stock only means the class is held.
- **Matching** allocates owned stock to requirements **exclusively**: one unit satisfies at most one requirement. A single ESP32 cannot be both nodes of a two-node mesh. With a version 1 inventory the answer also says how many allocated units rest on an estimate and which inferred parts would fill a gap (ADR-0020).
- **Suggestions** for a missing capability are found by **searching the registry**, so they improve as the registry grows. No hand-maintained lists.
- **Machines** (`example/machines.json`) are owned state like inventory, with fields named to match Project BINGO's machine record so one can be handed to a node without translation. Every capability needs a citation; a throughput needs a `how_measured`. Each machine says which version of the record it is: version 1 adds the skew and the fit record, and a version 0 record is still read as version 0.

`python scripts/validate.py` checks all three, and refuses a machine whose rate has no method attached, a fit measurement with no method or no date, and a field the machine's version of the record does not have. A wire end must name a pin its part's record lists, where the record lists them; it then prints how many wire ends it checked that way and how many it could not, because the part's record lists no pins (ADR-0023), and how many name a pin that the part's list, one that says it leaves pins out, does not have (ADR-0042). For a bom line with alternates in a version 1 manifest that passes, it also reports where each wired pin goes on each alternate, by the pin function they share, and lists the pins to wire by hand; `--alternates` prints every mapping (ADR-0024).

## Where it sits

Fourth peer in the platform — decided by [ADR-0001](DECISIONS.md), under the
engine-among-peers *shape* that [OpenDesignCore ADR-0007][adr7] set.

This line used to cite ADR-0007 directly, and that was wrong: ADR-0007 enumerates the platform's
peers as *electronics engine, Oh-Ben-Claw, AdvancedStudio, Project BINGO, Accelerapp*, and does
not name this repo. The claim is sound — it is just this repo's own decision to make, and it made
it. A citation pointing at a document that does not say the thing being cited is the precise
failure this platform's discipline exists to prevent. Found while
[ClawBot reported the identical defect in its own README][i15].

[adr7]: https://github.com/thewriterben/OpenDesignCore/blob/main/DECISIONS.md
[i15]: https://github.com/thewriterben/OpenDesignCore/issues/15

The peers, whatever the count turns out to be:

| | |
|---|---|
| [OpenPartsCore](https://github.com/thewriterben/OpenPartsCore) | what parts *are* — cited reference data |
| **OpenBuildCore** | what you *have*, and what you could make of it |
| [OpenCircuitCore](https://github.com/thewriterben/OpenCircuitCore) | electronics design for the thing you decided to build |
| [OpenDesignCore](https://github.com/thewriterben/OpenDesignCore) | the geometry, validated and provenance-carrying |
| [ClawBot](https://github.com/thewriterben/ClawBot) | the thing that moves — links, joints, actuators, and what they can reach |

Inventory is mutable user state and deliberately does not live in the registry (platform decision PD-2).

ClawBot is listed because it exists and emits manifests against **this repo's schema**, not because the peer set has been decided to include it — that question is open, and it is not this repo's to settle.

## Not this

- Not a parts database. Facts about parts belong upstream, with citations.
- Not a store: no pricing, no stock. Those are live and belong to distributor APIs, keyed by the ids here.
- Not a scheduler or a BOM tool. `sourcing` writes out what the manifests already say; it edits no bill of materials.
- Not a slicer. `machines.py` does pre-slicing triage — fit, material, feature floor — and hands anything requiring toolpaths to a real slicer.

## License

Apache-2.0 — see [LICENSE](LICENSE).
