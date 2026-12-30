# Decisions

Append-only. Newest at the bottom.

---

## ADR-0001 — A separate repo for inventory and ideation

**Date:** 2026-08-15
**Status:** accepted (extends platform decisions PD-2/PD-3, recorded in OpenDesignCore `wiki/concepts/platform-decisions.md`)

**Context.** PD-2 established that user inventory is mutable state referencing canonical part ids, deliberately not part of the cited reference registry. It did not say where inventory lives. Three candidates: inside OpenPartsCore, folded into Oh-Ben-Claw's deployment-generator (which already matches inventory to agent deployments), or its own peer.

**Decision.** Its own repo, a fourth Open*Core peer under ADR-0007's engine-among-peers shape.

**Consequences.** Reference data stays reviewable and citation-gated while inventory stays mutable and personal — the separation PD-2 asked for is structural rather than a convention. Oh-Ben-Claw's planner keeps its agent-deployment specialisation and its parity-fixtured config generation; this repo takes the general case. A fourth repo is a real maintenance cost, justified by the fact that inventory has a different lifecycle, different privacy posture, and different consumers from everything else.

---

## ADR-0002 — Quantity-aware exclusive allocation, and registry-derived suggestions

**Date:** 2026-08-15
**Status:** accepted

**Context.** Oh-Ben-Claw's `planDeployment` is the working prior art and was read closely before writing anything here. Its core is sound: capability tokens unioned across a board and its accessories, with desires expressed as all-of/any-of capability sets. Three properties of it do not survive generalisation beyond agent deployments:

1. **Presence-only matching.** Every check is `.length > 0` or `[0]`. A project needing two hosts is reported satisfiable by one board.
2. **No exclusivity.** Aside from one ad-hoc filter, a single item can satisfy several roles at once.
3. **Hardcoded suggestions.** Missing-hardware advice is literal string arrays in the function body; the registry is never searched, so suggestions go stale as the registry grows.

**Decision.**

- Requirements carry a **quantity**, and matching allocates stock **exclusively** — one unit satisfies at most one requirement. Shortfalls are reported as "short N of M", not as a boolean.
- Specific-part requirements are allocated **before** capability requirements, since a specific part has exactly one way to be satisfied and a capability requirement would otherwise consume its only unit and report a false gap.
- Suggestions are computed by **querying the registry** for parts providing the missing capability, excluding parts already owned.

**Consequences.** Results are honest about the case that matters most to someone standing at a parts drawer: not "can this be built in principle" but "can *I* build it with what is in front of me". Greedy allocation is not optimal — a pathological case could allocate a versatile part to a requirement a cheaper part could have filled, and report a false gap. Backtracking would fix it and is not worth the complexity until a real project exposes it; when one does, it belongs in a superseding ADR rather than a quiet rewrite.

---

## ADR-0003 — Apache-2.0

**Date:** 2026-08-15
**Status:** accepted (PD-4)

Uniform with OpenDesignCore, OpenPartsCore and OpenCircuitCore.

---

## ADR-0004 — A shopping list must state whether builds are sequential or simultaneous

**Date:** 2026-08-15
**Status:** accepted

**Context.** Aggregating gaps across projects into one buyable list needs a quantity per line, and there are two defensible answers. If you build projects one at a time, parts are reused, so you need the **worst single shortfall** — the max. If all the projects must exist at once, shortfalls **sum**. With the seed catalogue the answers differ: `two-node-mesh` needs 2 LoRa radios and `lora-relay` needs 1, giving **2 sequentially and 3 simultaneously**.

Picking one silently is how a shopping list under-orders — and under-ordering is discovered at the bench, after the parts arrive.

**Decision.** Sequential is the default, because building one thing at a time is the common case and it is the cheaper of the two errors to correct. `--simultaneous` sums. The chosen basis is printed in the human output and carried as a `basis` field in `--json`, so a consumer never has to infer it.

**Consequences.** One more flag, and a real distinction made explicit rather than assumed. The default can still be wrong for someone assembling a fleet — but they are told which assumption produced their list, which is the difference between a wrong number and an unexplained one. Neither mode models parts that are consumed destructively; that would be a third basis, and there is no case for it yet.

---

## ADR-0005 — Machines are owned state, and print time is never modelled

**Date:** 2026-08-16
**Status:** accepted

**Context.** "What can I build" has a second half the advisor could not answer: whether the user can actually *make* the physical parts. A project that needs a 260 mm bracket is not buildable on a 220 mm bed, and no amount of inventory matching will say so. So machines needed a home.

Two questions had to be answered before writing anything.

**Where machines live.** Machines are exactly like inventory: a record of physical objects a particular person owns, mutable, personal, and meaningless to anyone else. By ADR-0001's reasoning they belong here rather than in the cited reference registry, and `machines.json` is git-ignored the same way `inventory.json` is, with `example/machines.json` shipped as the template. Field names follow Project BINGO's machine record (`machine_id`, `driver`, `make`/`model`, `process`, `envelope_mm`, `materials`, `tier`) so that a machine described here can be handed to a BINGO node without translation.

**How print time is answered.** This is the decision with teeth. A volumetric estimate — part volume over an assumed extrusion rate — is easy, and is what most tools do. It is also a number with no provenance: it ignores travel, infill pattern, supports, cooling and acceleration limits, it is wrong by factors rather than percentages on anything but a solid block, and once printed it will be read as a measurement. That is precisely the failure mode the "never invent physical data" invariant exists to prevent, applied to a derived quantity instead of a datasheet value.

**Decision.**

- A time estimate is produced **only** when the machine record carries a `measured_throughput` its owner measured, and only when `how_measured` says how. The validator rejects a rate without one, because an unsourced rate is indistinguishable from a recalled one.
- Machines without a measured throughput answer **"requires slicing"**. Absence of an estimate is the honest default, not a gap to be filled.
- Even a measured estimate is labelled pre-slicing triage that a slicer supersedes, and the caveat travels in the returned result rather than in documentation.
- Fit is checked over all six **axis-aligned** orientations and the working one is named, because a part that fails flat often fits stood on end. Arbitrary orientations are out of scope and stated as such: finding them is a slicer's or a human's job.
- Every machine needs a `source.citation`, the same gate the reference registry uses. A capability is a physical claim about hardware.

**Consequences.** The system will frequently answer "I cannot tell you how long this takes", which is less useful than a number and more useful than a wrong one. Users who want estimates have a clear path: time one print, record the rate and the method. The shipped K2 Plus record demonstrates the discipline uncomfortably — its `envelope_mm` is a `1×1×1` placeholder marked `TODO(source)` because the build volume is not in the cited material, so every fit check on it fails loudly rather than passing on a guessed number. That is the intended behaviour, and a test pins it.

Axis-aligned-only fit will report false negatives on parts that need a diagonal. That is the safe direction to be wrong in, and the message says which check failed so a human can overrule it.

---

## ADR-0006 — Parts to be made are a third kind of requirement, not a part nobody sells

**Date:** 2026-08-16
**Status:** accepted (completes ADR-0005)

**Context.** ADR-0005 gave machines a model but left them beside the advisor rather than inside it: `machines.py` answered "can this be printed" about a size you typed, and `advisor.py` answered "can I build this" about parts you own. Neither could answer the actual question, which is whether you can finish the thing. Most real builds need a bracket, a case, a mount — parts nobody sells, that you make.

The cheap option was to model a made part as a `part_id` under some `mechanical/` namespace and let the existing gap machinery handle it. That is wrong in a specific and expensive way.

**A missing part and an unmakeable part fail differently and are fixed differently.** Short a LoRa radio? Buy one. Need a 260 mm stake on a 220 mm bed? Nothing you can buy fixes that — you redesign it, split it, or use a different machine. Collapsing both into "missing" would put an unmakeable part onto a shopping list, where it would sit unbought forever looking like an ordering oversight rather than a design problem.

**Decision.** A requirement is exactly one of three kinds: `part_id`, `capability`, or `make`. A `make` requirement carries `size_mm`, `material`, an optional `min_feature_mm`, and a quantity.

- Made parts are judged against the user's machines (ADR-0005) and reported under `fabricate`, **never** under `gaps`, so they cannot reach the shopping list.
- They take no part in the exclusive allocation. A fabricated bracket must not compete with the electronics for the one board in the drawer.
- A result carries **two** booleans, `buildable` and `makeable`, because one label cannot say which half failed and the two halves have different remedies. The rendered status names it: `BUILDABLE`, `MISSING PARTS`, `NO MACHINE`, `BLOCKED`, `PARTS OK, MACHINES UNKNOWN`.
- **No machines declared means `makeable: null` — unknown, not false.** The same rule as OpenDesignCore's undeclared scanner accuracy: absence of evidence is recorded as absence and never as a negative finding. `gaps` exits non-zero for `false` and zero for `null`.
- The validator checks a made part's **shape only** and never against owned machines. Projects are shareable; machines are personal. A project needing ASA is perfectly valid for someone with no ASA-capable printer — that is a capability gap the advisor reports, not an error in the file. Validating against machines would make a project's validity depend on who is reading it.
- `material` is required. A made part without one cannot be checked against a machine at all, and defaulting to PLA would be inventing a design decision on the author's behalf.

**Consequences.** "What can I build" finally answers the whole question, and answers it honestly in the case that used to be invisible: you own every component and still cannot finish, because the part you have to make will not fit anything you own. The seed catalogue now exercises both outcomes — `env-monitor`'s desk case is makeable on the example bench machine, `soil-moisture-nodes`' 260 mm probe stake is not, and `bird-feeder-cam`'s ASA housing fails on material rather than size. A test asserts both a `makeable` and a `no_machine` appear in shipped data, so the negative path cannot quietly stop being exercised.

`size_mm` in a project file is a design *intent* declared by the author, not a measurement. Real dimensions come from an OpenDesignCore provenance record, which `machines.py can-print --from-sidecar` reads directly. The project figure is what you check *before* you have a design; the sidecar is what you check after. Keeping both is deliberate, and the project files say so.

Three requirement kinds is the ceiling. A fourth — "salvage from something you own", say — would need its own ADR and a real case, not a guess that someone might want it.

---

## ADR-0007 — A project may declare a policy category, and absence is not neutral

**Date:** 2026-08-22
**Status:** accepted

**Context.** Platform decision PD-5 makes legality gating two-tier: design-time refusal at the assistants, fabrication-time refusal at the nodes, both speaking one vocabulary. Project BINGO owns that vocabulary in `v3/specs/REFUSAL-CATEGORIES.md`, and its spec names design-time assistants explicitly as applying the same category ids.

`machine.schema.json` already copies BINGO's node record field-for-field — `process`, `envelope_mm`, `materials`, `tier` — so that a machine on a bench and a machine offered to the network describe themselves the same way (ADR-0005). **The asymmetry nobody had noticed is that this repo borrowed the node side of that vocabulary and not the asset side.** A machine says what tier it is. A project — the thing that becomes an order — said nothing about what it is.

Reported by ClawBot, which emits projects from mechanism records and found a declared category could only travel as prose in `description`. That is not a workaround, it is a silent data loss: a downstream tool sees a project with no declaration and, by BINGO's rules, that *is* a declaration.

**Decision.** An optional `policy_categories: ["<id>", …]` on a project.

- **Field name and shape match BINGO's asset-manifest form exactly.** Same reason ADR-0005 copied the machine record: a project that becomes an order should describe itself the way the network expects.
- **Ids are stored verbatim and validated against no list here.** The taxonomy is BINGO's; its own spec says growth requires a spec revision rather than an enum edit, and a copy kept in this repo would drift out of date while looking authoritative — the registry-drift failure this platform exists to end, one layer up.
- **No version field.** BINGO does not version at the asset: it freezes the category list's hash into the job at order time, so an id's meaning is pinned by the order rather than by the project. Adding a version here would invent a second mechanism for something already solved elsewhere.
- **The validator checks coherence only, because that is all it can check without owning the taxonomy.** An unrecognised id passes. What fails: an empty list, a repeated category, and `none` declared alongside a real category — `none` means there is nothing to declare, so beside something it is two incompatible claims in one field, and left unchecked it would route as though the real category were absent.

**Consequences.** **Absence is not neutral, and this is the part worth remembering.** BINGO reads a missing declaration as `none` **declared**, carrying the same fraud consequences as misdeclaring a licence. That is the opposite of the absent-means-unknown rule the rest of this platform runs on — and it is right on BINGO's side, because a declaration is a claim somebody makes while an absent measurement is one nobody took.

The consequence for tooling here: a tool that routes an undeclared project onward is making that declaration on the author's behalf. The schema description says so. ClawBot's own position is to refuse to emit at all for an undeclared record; this repo does not adopt that rule, because a project is not automatically bound for a network — but anything in this repo that ever *does* route one should ask rather than assume.

Not done, deliberately: no seed project declares a category. Every category in the taxonomy is a claim about intent, and inventing one for a bird feeder to demonstrate a field would be putting words in an author's mouth. The tests carry the fixtures instead.

Still open upstream: `v3/specs/ASSET-GRAPH.md` does not carry `policy_categories` either — REFUSAL-CATEGORIES describes it as a "v0.2 proposal". This repo cites the spec that defines the field rather than waiting for it to be mirrored, and if ASSET-GRAPH settles on a different shape, this follows it.

---

## ADR-0008 — Manifest version 1 is a closed record, and a hostile value is refused, never cleaned

**Date:** 2026-12-11
**Status:** accepted

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`) writes its projects as OpenBuildCore project manifests, and its row A1 asks for schema version 1: the C1 record of section 7, illustrated by `env-monitor-modules`, a monitor built from modules (a board, a sensor breakout, a four-way lead, a printed case) with its wiring, assembly steps that each end in a check, firmware, power, safety and deployment. A version 0 project says what a build needs. A version 1 project also says how to build it, so its strings go further: a sketch path, a library and a core reach arduino-cli's command line (section 13, OD-10), a picture path reaches the file system, and an imported project comes from someone this repo has never met. The plan's red-team register names what such a file will try: linking a script or attaching G-code (C1), a path that climbs out of the project folder (T2), `; calc` in a field that reaches a command line (SEC-12), and mains wiring in a guided-tier project, where section 12 says the guided tiers contain no mains wiring at all.

There was no second version to switch to. `schema_version` was compared with `!= 0`, so `false` and `0.0` passed as version 0.

**Decision.**

- **The version picks the rules.** `schema_version` must be a JSON integer. Version 0 files are checked by the version 0 rules, unchanged, and version 1 files by the version 1 rules. Any other version is refused by name: a validator that guessed would check a newer file by rules that do not describe it. A file with no version is still a version 0 file missing a required field.
- **Version 1 is closed and written out.** Every field is present, null where there is nothing to say, and a field this validator does not know is refused. An empty list is refused in favour of null, except hazards, where `[]` states that there are none. A reader never has to tell "not applicable" from "forgotten", and a field nobody reviewed cannot ride along. `requires` keeps the version 0 shape, each requirement holding only the keys that apply, so the matcher reads both versions alike.
- **A hostile value is refused, never cleaned.** Cleaning is a guess at what the author meant, and the guess is where the attack hides. A path with `..` is refused, not normalised (T2). A field that can reach a command line holds a token from a pattern, and a shell metacharacter in it is refused rather than quoted (SEC-12), so a slip in the rule that commands take their arguments as a list is still not an injection. A leading `-`, which a command line reads as an option, is refused the same way.
- **A manifest holds no G-code, no binary and no script, and links to none (C1).** A path is relative, uses `/`, and ends in an extension allowed for its use: a model, a picture, a sketch. A G-code, script or executable extension anywhere in a file name is refused, which catches `case.gcode.3mf`. The one link allowed is a hash-pinned https source reference with no query, fragment, user information, percent-encoding or numeric host. Free text is scanned for links, script tags, G-code, long encoded runs and invisible or control characters.
- **The guided tiers hold no mains.** Rungs 1 and 2 are read as the guided tiers, after the plural in section 12, which is also the stricter reading. A mains supply, a mains hazard or a net named for mains (`MAINS_L`, `230VAC`, `AC_N`, `LIVE`) refuses a project there, and a rung that cannot be read is held to the guided rule. Rungs 3 and 4 may work with mains and must declare the hazard.
- **An imported or user-defined project carries a person's refusal-category declaration.** `policy_categories` is written out. A catalogue project's null is the catalogue's own declaration of none (PD-5, ADR-0007). A project marked `imported` or `user-defined`, or marked anything this validator cannot read, needs a list from a person, and `["none"]` is one (studio plan, section 15.1, house rule 12). Ids are checked for shape only, as ADR-0007 decided.
- **A manifest stores no price and no flash setting.** A price is stale once written (C1). A port, a board identifier or an upload command would let a downloaded file choose what runs on the user's machine (SEC-12). Both are refused by name.
- **The validator is the definition.** The rules live in tables in `scripts/validate.py`. `schema/project.v1.schema.json` is generated from them by `python scripts/validate.py --write-v1-schema`, and a test fails when the file and the tables differ. What a JSON Schema cannot say (cross-references, the mains rule, the declaration rule, the text scan) is written into the generated file's description. Edit the tables, not the file. The version 0 schema stays hand-written and unchanged.

**Consequences.** A version 0 file gets none of this. A file that says version 0 is checked by version 0's rules, so whatever imports projects has to require version 1, or a hostile file opts out by saying 0. In the same way, `trust` is a claim a file makes about itself: the importer sets it, and a downloaded file that says `catalogue` is not believed.

This validator sees names, not contents. A `.3mf` is a zip and can carry G-code inside it; looking inside an archive is the fetcher's job, along with every other network rule. Mains is found from what a manifest declares and how it names nets, so a relay switching mains on a net named `RELAY_IN` passes; a mains rating in the parts registry would close that.

`env-monitor-modules` is a test fixture (`tests/fixtures/`), checked against placeholder part ids. The real project arrives with A2 in `data/projects/`, and `env-monitor` stays the custom-board project (CMP-06). A2 also has to teach `scripts/advisor.py` and `obc_mcp` about versions: the advisor loads projects without looking at the version, and `obc_mcp` reports a missing `difficulty` as an empty string where version 1 writes null.

Still open: the plan's C1 asks for category ids to be checked "against ProjectBINGO's refusal taxonomy", which ADR-0007 declined; this change follows ADR-0007 and leaves the plan's wording to be reconciled. The plan names neither the hazard kinds nor the trust levels, so the ones here are proposals. No voltage ceiling is set for extra-low voltage, because none is cited yet. Emoji that need a joiner or a variation selector are refused along with the invisible characters.

## ADR-0009 — The advisor reads version 1: the bill of materials adds stand-ins, not needs, and filament is a need matched by class

**Date:** 2026-12-12
**Status:** accepted

**Context.** Row A3 of OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`, section 19.2) asks the have-and-need answer to read version 1 manifests: `scripts/advisor.py` (`what-can-i-build`, `gaps`, `inventory`, `shopping-list`) and the same answers through obc_mcp (`what_can_i_build`, `gaps`, `shopping_list`). A version 1 manifest (ADR-0008) says more than its `requires`. Its `bom` gives each part a ref, a role, the alternates it may be swapped for, and whether it is optional. Its `printed_parts` name the material each printed part is printed in. The plan's section 11 counts filament as stock, and its join J1 has the inventory entered by hand until the bench catalogue exists. ADR-0008 left the advisor loading every project without looking at the version, and gave the teaching to A2. A3 cannot read version 1 without it, so this change does it.

**Decision.**

- **The version is read, and any other is refused by name.** The advisor reads versions 0 and 1 by the rule ADR-0008 gave the validator: the version is a JSON integer, so `true`, `1.0` and `"1"` are not versions. Any other version is refused with the file's name. `load_projects` raises `ValueError`. The command line stops with its message, as it does for an inventory it cannot resolve, and obc_mcp returns it as a tool error. obc_mcp's `list_projects` reports each project's `schema_version`, and reports a missing `difficulty` as null, which is how version 1 writes it.
- **`requires` is still the list of needs.** ADR-0008 kept its shape so the matcher reads both versions alike. A bom line adds no need; it says how a need may be met. A line that is not optional and that `requires` does not name is not read as a need, and nothing yet checks that the two agree (see Consequences).
- **An alternate widens a need, after the part itself.** A need for a part may be met by the alternates that every bom line naming that part allows: the intersection, in the first line's order. A union would let one line's stand-in override another line's refusal of it. The part itself is taken first, then each alternate in turn, so a need can be met partly by each. ADR-0002's narrowest-first order gains a rank: a part with no alternates, then a part with alternates, then a capability. A short part's suggestions list the part, then its alternates.
- **An optional line is reported, never a gap.** A bom line marked optional, and not named in `requires`, is settled after every need and after the filament, from whatever they left, so an extra never takes stock a need could use. It is reported with what was found for it and what is short. It never enters `gaps` or the shopping list, and never makes a project unbuildable. If `requires` names the part, it is a need.
- **Filament is one line per material class.** Printed parts are grouped by their `material`, and each class becomes one line, `filament:<class>`, naming the printed parts it is for. A spool is a registry record whose OpenPartsCore identity (OpenPartsCore ADR-0007) has form `filament`. Its class is the identity's polymer as the vendor names it, lowercased, and is read from the cited record, never from the inventory. The review status is not read: it judges a data sheet's values, not what the product is. The diameter is not read either, because no machine record states one yet. No word is mapped onto another. `PLA+` is not `pla`, because mapping it would claim two products interchangeable without a source, so a class no spool names comes out missing. A printed part with no material gives an `unstated` line that blocks nothing. Filament is matched against the stock the parts left, so a spool already counted for a need is not counted again.
- **No mass is estimated, and held is not enough.** `mass_g` is null, and `mass_basis` says why: the slice record gives a print's filament mass, and no slice record records it yet. A mass worked out from a density, an infill and a volume would be a material property without a source. So a class is `held` when a spool of it is in stock, and the report says that this does not mean there is enough. A `missing` class makes `buildable` false, because filament is a need (studio plan, section 11).
- **The shopping list names filament apart, with no quantity.** ADR-0004's bases need a number: the largest shortfall for sequential builds, the sum for simultaneous ones. Filament has no number yet. So missing filament is listed by class, with the projects it would unlock and up to five registry records of that class to consider, apart from the parts and with no quantity.
- **ADR-0006 holds.** A printed part is judged against the machines, as any made part is, and never enters the shopping list. What enters it is a spool, which is bought. So missing filament counts against `buildable`, the shopping question, and never against `makeable`.
- **Version 0 answers do not change.** A version 0 project gets `filament` and `optional` as empty lists, and the rest of its answer is what it was. `tests/test_v0_parity.py` holds this. It runs the eight shipped projects through a frozen copy of the advisor as of 169586e (`tests/fixtures/advisor_before_v1.py`, checked by its git blob id) and through this one. It then compares the results, the reports and both shopping lists.

**Consequences.** A version 1 answer is only as good as its bill of materials: a stand-in the manifest does not list is not offered, however well it would fit. A required bom line that `requires` leaves out is not a need, and nothing reports it; the validator should cross-check the two lists, and that is left for a later change. Until machine records state a filament diameter, a spool of the right class is counted whatever its diameter. Until the slice record gives a mass, a held class may still run short.

The inventory schema is unchanged. A spool is a registry record held by `part_id` and `qty` like any part, entered by hand until the bench catalogue exists (J1), and its `qty` counts spools, not grams.

The JSON only gains keys: `filament` and `optional` on a result, `alternates` on a requirement that has some, `filament` in `shopping-list --json`, and `schema_version` in `list_projects`. No key changes meaning. The refusal check on lists (studio plan, T17) is not part of this change, and its tests remain open.

---

## ADR-0010 — A printed part names its model by the OpenDesignCore id, name/version, and version 1 is amended in place for it

**Date:** 2026-12-13
**Status:** accepted

**Context.** Row A2 of OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`, section 19.2) asks for two pre-designed projects. The second is the webcam stand, the first project whose printed part is generated: OpenDesignCore builds it as the model `webcam-stand/0.1` (plan row A9). Version 1 (ADR-0008) gave `printed_parts[].model` the `id` token, lowercase letters, digits and hyphens, so it could not hold that string. OpenDesignCore names every model `name/version` (`camera-mount/0.3`, `calibration-block/0.2`), and that whole string is what its `list_models` returns. A manifest holding only `webcam-stand` would leave the version to whoever reads it: a later `webcam-stand/0.2` with other inputs would be picked up by a manifest written and checked against 0.1, and a fit record could not say which model it was a record of.

Three forms were put to Benji on 2026-12-13: one field holding the id as OpenDesignCore writes it; two fields, a name and a version; and the bare name with the version left to the reader. He chose the first.

**Decision.**

- **`model` holds the OpenDesignCore id, whole.** A new token, `model_id`: the `id` token, one slash, and a version of two numbers with no leading zeros (`webcam-stand/0.1`). The field is compared as one string with what `list_models` returns, with nothing split or joined on the way. A name without a version is refused, and so is every near miss: one number, three numbers, a `v`, another separator, upper case, a second slash.
- **The shape is read from the ids OpenDesignCore has today.** Every model id on its main branch is a lowercase hyphenated name, a slash and two numbers. OpenDesignCore states no grammar for them. If it issues an id outside this shape, the token is widened here, in a change of its own.
- **Only this field takes the slash.** `id` is unchanged, so a material, a tool, a `make` name and a fit-critical feature still refuse it. `/` and `.` were never shell metacharacters (SEC-12), and the token admits no `..` and no path of more than one slash, so a model id cannot be read as a path that climbs.
- **The id is checked for shape only.** The validator does not ask OpenDesignCore whether the model exists, for the reason ADR-0007 gave for category ids: a copy of another repository's list goes stale, and CI here checks out OpenPartsCore, not OpenDesignCore. Whatever runs the model finds out, and refuses by name.
- **Version 1 is amended, not followed by a version 2.** ADR-0008 says a new field needs a new schema version, and this is not a new field: it is the pattern of one that no file could use. When this was decided no manifest in any repository had a `model` that was not null. `env-monitor-modules` writes `printed_parts: null`; the only value was the placeholder in `tests/fixtures/env-monitor-modules.json`, changed here to `placeholder-case-model/0.1`. Nothing reads the field yet: the advisor reads a printed part's `material` and no more (ADR-0009). A version 2 would have left version 1 with a field that can name no model, and every reader with two versions to carry for a difference no file shows. The next change to a field that files already use is a version 2.
- **A generated part's `size_mm` is a limit.** `requires` needs a line, and for the stand the only honest one is `make`, which needs a size. The stand's size follows from the webcam it is generated for, so the manifest cannot know it. ADR-0006 already reads `size_mm` as intent declared before there is a design, with the real dimensions coming from OpenDesignCore's provenance. For a generated part the intent is an envelope: the largest box a part built from this entry may fill, 150 x 150 x 200 mm for the stand, and the line's note says so. Benji chose this over a nominal size on 2026-12-13.
- **Measurements are inputs to a run, not part of the entry.** The stand's `params` is null. The webcam's clip is measured when the model is run, and those figures belong to that run and to the fit record (plan row A5), so one catalogue entry serves any webcam with a clip.

**Consequences.** Moving a project to a new model version is an edit to its manifest that review sees, which is the point. A manifest can name a model that does not exist and still validate.

Nothing checks a run against the limit: a stand generated larger than 150 x 150 x 200 mm is not refused anywhere yet. The advisor judges the limit against the machines, so its "can make it" for a generated part means the largest allowed part fits, and the real part is checked after the run, from its provenance, as ADR-0006 describes.

Measuring the clip has no step of its own. A step ends in a check, and no check kind fits "measure this and give the figures to the model"; the stand's description, tools and skills say it instead. Plan row A5's case model for `env-monitor-modules` inherits the id form, and will show whether a measuring step is needed.

---

## ADR-0011 — The machine record gets a version 1: skew in axis_calibration, and a fit block of dated measurements

**Date:** 2026-12-14
**Status:** accepted

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`) keeps a printer fit record, and its contract C4 puts it here: a `fit` block in the machine record, "as a new schema version", with machine scale staying in `axis_calibration` and skew becoming a field there. Row A5 builds on it: OpenDesignCore's fit gauge writes the numbers and turns them into model inputs, and OBCSlicer's profile generation reads the machine record for its limits and for the skew correction a print has to load.

Three things were true of the version 0 record. The K2 Plus's XY skew, measured on 2026-08-25, was recorded only as a paragraph of the record's note, which no program reads. The same record carried `max_layer_height_mm`, `min_layer_height_mm` and `nozzle_type` under `constraints`, where `schema/machine.schema.json` allows none of them. And nothing noticed, because `scripts/validate.py` never read that schema: its machine checks were written by hand, did not look at `constraints`, and did not look at a machine's own `schema_version`. A check that cannot fail is not a check.

No fit has been measured on any machine. This record decides the shape a measurement will be written in, and holds no measurement.

**Decision.**

- **A machine's own `schema_version` picks the rules.** It must be a JSON integer. A version 0 record is checked by version 0's rules, a version 1 record by version 1's, and any other version is refused by name, never checked on a guess. A record with no version is refused. The file around the records (`owner`, `note`, `machines`) is unchanged and its own `schema_version` stays 0, so one file may hold records of both versions, and a reader tells them apart by the integer on each machine. That is where OBCSlicer's G-code check already looks.
- **Version 1 is closed and written out, as the manifest's is (ADR-0008).** Every field is present, null where nothing is known, an unknown field is refused, and an empty list is refused in favour of null. Null means "not measured" or "not known". It never means zero.
- **`axis_calibration` and `skew` are the one exception: a key is present only when it was measured.** This is version 0's rule for an axis, and it is kept because OpenDesignCore's calibration reader treats every key it finds there as a verified axis. An axis written as null would be read as a claim.
- **Skew is a field of `axis_calibration`, by plane.** `skew.xy`, `skew.xz` or `skew.yz`, each with `measured_on`, `angle_deg`, `how_measured` and `correction`. `angle_deg` is the size of the angle, with no correction applied; 0 is "measured, and square". The K2's three measured lengths stay in `how_measured`, in the words of the note they were moved from, because nothing reads them as numbers. `correction` is null, or names the `firmware_profile` the printer saved the correction under and says how it was applied. That name is a token and never a text, because OBCSlicer's start template will write it into a G-code line.
- **`constraints` gains the three fields the K2 record already carried.** `min_layer_height_mm`, `max_layer_height_mm` and `nozzle_type` are facts about the machine, cited in the K2's source, and profile generation reads them. They are allowed in version 1 and remain refused in version 0.
- **The fit block is a list of entries, or null.** An entry is keyed by `material`, `nozzle_diameter_mm`, `layer_height_mm` and `orientation`, and the machine is the record it sits in. It holds `outer_offset`, `inner_offset` and a `clearance` for each of `press`, `snug`, `sliding` and `loose`. Each of those six is null, which says it was not measured, or a measurement: `value_mm`, `how_measured`, `measured_on` and `valid_until`, all four required. A measurement of zero and a number nobody measured are therefore different on the page. An entry that measures nothing is refused, and so are two entries with one key.
- **What the numbers mean is fixed here, because C4 names them and does not define them.** A clearance is the gap per side, in millimetres, drawn in the model between two mating features that gave that grade of fit when printed; a negative value is an interference. Per side is how OpenDesignCore's models already take a clearance. An offset is the printed size minus the modelled size across the feature: outer for a peg or a width, inner for a hole or a slot. `orientation` is the plane the fitted cross-section was printed in (`xy` for a hole or a peg whose axis is vertical).
- **Each number has one owner (C4).** The fit block holds no machine scale and no skew, which `axis_calibration` owns, and no material shrinkage, which the material's own record owns. Its objects are closed, and a field there whose name says scale, skew or shrink is refused with a message that names the owner.
- **An expired measurement is a valid record and an unusable number.** The validator does not know what day it is, and an old measurement is still a true account of what was measured, so it is not refused. The reader decides: `fit_lookup` in `scripts/machines.py` takes the day as an argument and answers each number as `unmeasured`, `valid` or `expired`. For an expired number `value_mm` is null and the old figure moves to `expired_value_mm`, so a reader that takes the value without reading the state gets nothing, not last year's clearance. `valid_until` is the last valid day. Only the command line reads the clock.
- **Version 0 is now held to its own schema.** The version 0 path reads `schema/machine.schema.json` and refuses a field wherever that schema closes an object. These were always version 0's rules; nothing enforced them. The schema file is unchanged.
- **The validator is the definition.** Version 1's rules live in tables in `scripts/validate.py`, walked by the manifest's own walker. `schema/machine.v1.schema.json` is generated from them (`python scripts/validate.py --write-machine-v1-schema`), and a test fails when the file and the tables differ.

**Consequences.** The shipped K2 record is version 1, and two readers outside this repository stop on it by name until they are taught it. OBCSlicer's G-code check requires `schema_version` 0 on the machine it is given and exits 2 on any other; the four fields it reads have kept their names and places. It also refuses a limit that is present and not a number, and version 1 writes an unknown limit as null (the K2's `max_bed_temp_c`), so accepting version 1 there is two changes: its version test, and reading a null limit as no limit. OpenDesignCore's calibration reader walks every key of `axis_calibration` and expects a `residual_pct` on each, so it stops on `skew`; it needs to read `x`, `y` and `z` only. Neither fails silently. OBC Master should not pin this change before both are done, or should do all three together.

A real `machines.json` (git-ignored, the user's own) whose version 0 records carry a field the schema forbids is refused from now on. The remedy is the one applied to the K2: make the record version 1.

The fit numbers' meanings and the orientation vocabulary were chosen here, before any gauge exists. While no file holds a fit entry they can be amended in place, as ADR-0010 amended the manifest. Once a measured entry exists, changing them is a version 2.

Skew has no direction. The K2's note gives three lengths and an angle, and the firmware correction is built from the lengths, so nothing yet needs a signed angle. A second plane or a second machine may.

`can_print` gains a splitting answer, and it is a count. The plan lists splitting beside bed fit and orientation and does not say what it returns: a count of pieces, a flag that size is the only thing in the way, or a cut plan. Benji chose the count on 2026-12-14. A part that fits in some orientation answers that no split is needed. One that fits in none stays refused and is told a number of pieces: along each bed axis, the part's length over the envelope's, rounded up and counted on the decimals as written, in the orientation of the six that needs the fewest pieces, the part as modelled winning a tie. Nothing is added for joints or clearance, since neither has a measured number; every piece is assumed printed in the same orientation; and the count says neither where the cuts go nor whether the part may be cut at all. It is not shown to be the smallest count over every way of cutting: pieces turned one by one after cutting are not tried. A cut plan needs the geometry and belongs in OpenDesignCore.

---

## ADR-0012 — Sourcing level 0: the shopping list as upload files, from the hints a person wrote down, aged against a stated date

**Date:** 2026-12-15
**Status:** accepted. The two distributors that get a file are DigiKey and Mouser: Benji's choice, made 2026-12-16, of the pair that was built as the recommendation. Changing either is still an edit to one table (`DISTRIBUTORS` in `scripts/sourcing.py`). Neither upload has been tried.

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`, section 10) sets four levels of sourcing. Level 0 has no account, no key and no network: from the hints in a manifest the studio writes one BOM file per distributor and a readable shopping list, and the user uploads the file and checks out. Row A4 of section 19.2 is its acceptance: two distributors' BOM import accepts the files, checked by hand; every line, the modules included, names a source that a person checked on a stated date, with its region and the lead time the source stated then, or a note that it stated none; a hint older than the stated age is flagged; nothing priced is stored.

What the manifests hold was counted before any code, at commit `8bbbb8ac`. Of the eleven projects, eight are version 0 and have no bill of materials. The three version 1 projects have 14 bom lines between them (env-monitor-modules 5, scan-bench 9, webcam-stand none). **Three lines carry a hint, four hints in all, every one in env-monitor-modules. None states a region and none states a lead time.** Three are a maker's part number and one is a shop's listing name. So the export's commonest answer today is that no source is recorded, and it has to say that plainly instead of looking complete.

What the two distributors publish was read on 2026-12-15 and is set out below. Neither publishes a fixed file layout.

**Decision.**

1. **A read, beside `shopping_list`.** The code is `scripts/sourcing.py`; `advisor.sourcing_export` calls it with the shopping list the advisor already worked out, so the quantities and their basis (ADR-0004) cannot differ from `shopping-list`. The command is `python scripts/advisor.py sourcing`, and the obc_mcp tool is `sourcing_export`. It returns the files as text. It opens no file for writing, reaches no network and holds no key, and a test holds it to that.
2. **Four files.** `shopping-list.csv` keeps everything: one row per hint, and one row saying `none recorded` for a line that has no hint. `shopping-list.txt` is the same list as text for a person to read first. `digikey-bom.csv` and `mouser-bom.csv` are the upload files.
3. **Nothing is filled in.** A source is named only where a manifest's `distributor_hints` names one, with the `checked_on` date as written. A null `region` or `lead_time_days` is written `none recorded`. A hint is read as being for the line's own part: an alternate is named, with the words that no source is recorded for it. A capability (version 0) and a filament class have no part chosen, so they have no source and say so. The counts returned with every answer say how many lines name a source and how many do not.
4. **Age is counted to a date the caller states.** `as_of` and `max_age_days` are both required, by the command and by the tool, and neither has a default. The clock is never read, so the same inputs give the same files on any day, and a test holds it to that. A hint's age in days and one word for its freshness go in the list, the text and the counts. The rule is Benji's (2026-12-15), and it is one function, `hint_freshness`: a hint exactly `max_age_days` old is `fresh`, since the plan flags one "older than the stated age"; an older one is `stale`; and one dated after `as_of` is `postdated`, told apart from both and trusted no more than a stale one, because a date that has not come yet is more likely mistyped than checked.
5. **An upload file holds only what a fresh maker's part number covers.** One row per part: the first `maker-part-number` hint, in the manifest's order, that is not flagged for age. Everything else is left out and listed under `left_out_of_distributor_files` with the reason: no source recorded, no maker's part number recorded (a listing name cannot key an import), every number flagged for age, optional (unless `include_optional`), a capability, a filament class. A flagged hint stays in the list with its flag. It leaves the upload file because that file is made to be paid for and has no column that would carry the flag along.
6. **The column names are OpenBuildCore's own.** Both distributors ask the person, after the upload, which column is which. The columns are the maker's part number, the quantity, the maker, the part id as the buyer's own reference, and the part's name. The maker column carries the hint's `source` id as written.
7. **A hostile cell is refused, never cleaned** (ADR-0008's rule). A value with a control character, or one that starts with `=`, `+`, `-` or `@`, which a spreadsheet reads as a formula, stops the export with an error that names the cell.
8. **No price.** A manifest holds none (ADR-0008), nothing here could add one, and a test looks for one in every key, header and file.

**What the distributors' pages say (read 2026-12-15).**

- **Mouser**, help page "How to Create a New BOM" (`https://www.mouser.com/en/help/tools/how-to-create-a-new-bom`), read in a browser. An uploaded spreadsheet is XLS, XLSX or CSV, under 4 megabytes, with a file name under 260 characters. After the upload the person maps the columns, and at least one of Mouser Part Number and Manufacturer Part Number has to be mapped. A file can exceed a number of allowed lines, which the page does not give. The page also describes a paste box that takes one part number and one quantity a line, separated by a space or a pipe; no file is written for it. `TODO(source)`: the line limit, whether a header row is expected, whether a quantity must be mapped, whether unmapped columns are ignored, the encoding, and whether the upload needs an account.
- **DigiKey**, read through a fetch tool and not re-read (the browser stopped at DigiKey's bot check, which was left alone). The press release of June 2021 for myLists (`https://www.digikey.com/en/news/press-releases/2021/june/digi-key-electronics-launches-mylists-consolidated-list-management-system`) says a list takes up to 1,000 line items. The help page on quotes (`https://www.digikey.com/en/help-support/place-an-order/request-quote-online`) says a parts list is uploaded from the My Lists page and its columns mapped. The answers to its list management webinar (`https://www.digikey.com/en/blog/q-a-from-digi-keys-list-management-webinar`) name one column type, Customer Reference, for a buyer's own part number. `TODO(source)`: the file types, the file size, the limit today, whether a header row is expected, which columns must be mapped, whether unmapped columns are ignored, the encoding, and whether the upload needs an account.
- Both list Adafruit and SparkFun as manufacturers, seen in search listings of their product pages and not on a page that says so. `TODO(source)`.
- Nothing either distributor publishes names a delimiter, a quoting rule or an encoding. The files are comma-separated, quoted as RFC 4180 has it, with a header row, CRLF line ends and UTF-8 without a byte order mark. That is a choice, and the hand check is what tests it.

**What a manifest cannot say yet.** The acceptance text asks for four things version 1 cannot carry. None is derived or guessed here, and no schema change is made in this change: each alters the manifest contract and is its own decision.

- *"The lead time the source stated then, or a note that it stated none."* A null `lead_time_days` does not tell "the source stated none" from "nobody wrote one down", so the export says `none recorded`, which is true of both. The smallest change is a sentence in the manifest's ADR saying which of the two null means, and a re-check of the four hints written before it. The same holds for `region`.
- *A distributor's own part number.* `hint_kind` has `maker-part-number` and `listing-name` and no kind for a distributor's stock number, so an upload file can only be keyed by a maker's number, and a part known only by a listing name cannot be in one. The smallest change is a third kind.
- *Whose number it is.* `source` is an id with no stated meaning. In the four hints written so far the maker is also the shop (Adafruit, SparkFun), so reading it as the maker is right for them and would be wrong for a hint whose source is a distributor. The smallest change is a sentence saying that the `source` of a `maker-part-number` hint is the maker.
- *Which part a hint is for.* A line with alternates has one list of hints and no way to say that one is for an alternate (ADR-0009's stand-ins). The smallest change is an optional part id on a hint.

The acceptance text's "every line names a source" is a statement about the manifests, and today's do not meet it: 3 of 14 lines do. The code can count that, and does; it cannot make it true.

**Consequences.** Whether either import accepts its file is not measured: a person tries the two uploads, and until then the acceptance's first sentence is open. The two files differ by one header name, because neither distributor fixes a layout; they stay two files so that each can be held to its own limits (a file over a stated limit carries a warning and is not cut) and can diverge when a page is read that says more. A part number with a leading zero survives in the file and is lost if the file is opened in a spreadsheet and saved again. Level 0 looks nothing up: whether a part is in stock, what it costs and how long it takes are the distributor's page to say, on the day the person uploads the file.

**Alternatives rejected.**

- **Read the clock for a hint's age.** Then the same manifest gives a different answer tomorrow, a test cannot pin it, and a caller cannot ask "as of the day I plan to order".
- **Count a hint dated after `as_of` as fresh.** One line shorter, and a mistyped year would pass as the newest check in the file.
- **Give `max_age_days` a default.** The plan says "a stated age". A default is an age nobody stated, and it would decide which rows reach an upload file.
- **Keep a flagged hint in the upload file.** The plan says a hint past the age is flagged, not trusted. In the list it carries its flag. In a file uploaded to a checkout page it would look like any other row.
- **Write a row for every hint of a part.** Two hints for one part name two makers' products, and the person would order the part twice.
- **Clean a cell that starts a formula** (a leading apostrophe, or dropping the character). That changes what the manifest's author wrote, in a file that orders parts. ADR-0008 already chose refusal.
- **Add the missing fields now.** Each is a change to the manifest contract that other readers hold, for data nobody has written yet.

---

## ADR-0013 — The user's store: one folder named by OBC_STORE, with an export and a restore held to a list of hashes

**Date:** 2026-12-16
**Status:** accepted. No real store has been made: this change adds the code and its tests, and every store it has written was inside a test's temporary folder.

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`, row F3 of section 19.1) asks that "the user's store is one folder whose location is configuration (on drive A on this PC), with an export and a restore that are tested by a round trip". Its addition 30 is "Backup, export and schema migration for the user's store".

Before this change there was no store, only two files found two different ways. The MCP server read `OBC_INVENTORY` and `OBC_MACHINES`. The three scripts (`advisor.py`, `machines.py`, `validate.py`) did not read those variables at all: they took `--inventory` and `--machines`. With nothing given, every one of them read `example/inventory.json` and `example/machines.json`, and nothing in an answer said so. That matters more since ADR-0011: the example machines file holds one record with a real printer's measured axis calibration and two that are illustrative or synthetic, so an assistant asked "what fits my printer" would answer from a file that is nobody's, in the same words it would use for the user's own.

**Decision.**

- **One environment variable, `OBC_STORE`, names the folder.** An environment variable because the MCP server is started by a client that gives it a command line and an environment and nothing else, because the two settings it replaces as the main way in were already environment variables, and because a configuration file would need a location of its own, which is the same question again. The value must be a full path. A relative one is refused: it would name a different folder from every working directory, and a store that moves with the caller is not one folder.
- **A store is a folder that holds `store.json`**, which says `kind` `openbuildcore-store` and `schema_version` 0. The files in it have fixed names, `machines.json` and `inventory.json`. The marker is what tells a store from a folder that merely exists, so a mistyped path or a drive that is not mounted is refused by name. A configured store that is not there is never answered from the example files.
- **One resolver, `scripts/store.py`, for all four callers.** For each of the two files, in this order: a path the caller gave (`--machines`, `--inventory`), then `OBC_STORE`, then the file's own variable, then the example. The three scripts therefore read `OBC_MACHINES` and `OBC_INVENTORY` now, which they did not before.
- **`OBC_MACHINES` and `OBC_INVENTORY` are kept, as one-file overrides for when no store is configured.** A setup that names one file keeps working. Either of them set beside `OBC_STORE` is refused, for the file it names: that is two answers to one question, and an export of the store would leave out the file actually in use.
- **Example data says that it is example data.** Every obc_mcp answer that read the inventory or the machines carries a `data_source` block: for each file its path, how it was found (`argument`, `store`, `variable`, `example`), whether it is the shipped example and whether it is present, then `example_data` and, when that is true, a `note` in words. The scripts print one line on stderr and leave stdout as it was, so a caller that parses `--json` output keeps the shape it had. "Example" is decided by which file was read, not by how it was reached: `OBC_MACHINES` pointed at `example/machines.json` is still example data.
- **Four obc_mcp answers change shape to carry it.** `inventory`, `what_can_i_build`, `list_machines` and `can_print` returned a bare list; they now return an object with `data_source` and the list under `items`, `results` or `machines`. `gaps`, `shopping_list`, `sourcing_export` and `can_print_design` already returned an object and gain the one key. `list_projects` reads no user data and is unchanged.
- **A missing machines file in a store is "no machines declared"** (ADR-0005's reading of absence), and obc_mcp answers it with an empty list and `present: false`. A problem with the configuration itself is raised as an error the MCP library reports as a tool error; it does not end the server.
- **`python scripts/store.py init <folder>` makes an empty, valid store** in a folder that does not exist or is empty: the marker and an inventory with no items. It writes no machines file, no owner and no date, and copies nothing from `example/`. A folder that holds anything is refused and left untouched.
- **`copy-example-machine <machine_id> --measurements keep|drop` is the separate, explicit way to start from a shipped record.** `--measurements` has no default. A shipped record may carry measurements taken on one particular machine (`axis_calibration`, `measured_throughput`, `fit`), and whether they describe the user's machine is the user's to say. `drop` leaves each of those blocks unmeasured in the record's own version's terms: absent in a version 0 record, null in a version 1 record (ADR-0011). The result is checked by `validate.check_machines` before it replaces the file.
- **`export <archive>` writes the whole store to one zip file.** Every file under the folder, in name order, stored and not compressed, with one fixed timestamp, followed by `export-list.json`, which gives each file's path, size in bytes and SHA-256. The archive is written under a temporary name, read back by the same check restore runs, and only then given its name, so an archive this command reports was restorable when it was made. It refuses to write inside the store, to write over an existing file, to follow a link, and to export a folder that is not a store; the example files are never exported as one.
- **`restore <archive> <folder>` rebuilds a store in a folder that does not exist or is empty.** The whole archive is checked before a byte is written, and each of these is refused with its own message: a folder that holds anything; an entry whose name is an absolute path, steps out with `..`, holds a colon (a drive letter, or a Windows file stream) or a backslash, or is a name Windows would silently change; two entries one folder cannot hold apart; an archive with no list; a file the list does not name; a file the list names that the archive lacks; a size or a SHA-256 that differs from the list. Each file is then read back from the disk and matched again. If anything fails, the folder is left as it was found.
- **No path is special in the code.** The store is wherever `OBC_STORE` says. That this PC's C: drive is not to be written to is a rule about this PC, kept by what `OBC_STORE` is set to, not by a line of code that would be wrong on every other machine.

**Consequences.** A caller of the four obc_mcp tools that returned a list now gets an object. No code in OBC Master's other components read those answers when this was written (searched: Oh-Ben-Claw, OpenDesignCore, OBCSlicer, OpenCaptureCore and the studio documents), but a prompt or a person that expected a list sees a different answer. A setup with nothing configured behaves as before and now says, in every answer, that it is reading the example.

The list of hashes shows damage: a truncated copy, a bad sector, a file changed by hand. It is not a signature. Someone who can rewrite a file in the archive can rewrite the list with it, and nothing here claims otherwise. The archive's own SHA-256 is printed by `export` for the person to keep somewhere else if they want that.

An export carries files only: an empty folder in the store is not in the archive. Two exports of the same store are the same bytes, measured on one Python (3.14.7, Windows); the same across Python versions is not claimed. A store file whose name restore would refuse (a colon cannot occur on Windows, but `nul.txt` or a name ending in a dot can on other systems) stops the export with the file named, instead of producing an archive that cannot be restored on this PC.

Not in this change: the inventory-evidence schema (the studio plan's contract C3), any migration of an old file to a new schema version (a version 0 machines file is read from a store as version 0, as everywhere else), any change to the manifest schema, and the user's own store. `store.json` and `export-list.json` each carry a `schema_version` of 0 so that a later change to either has something to count from.

**Alternatives rejected.**

- **A configuration file that names the store.** It needs a location, which has to come from an environment variable or a fixed path under the user's profile. The first is this decision with an extra file; the second puts a fixed place on a drive this project does not write to.
- **Replace `OBC_MACHINES` and `OBC_INVENTORY` outright.** It would break a setup that names one file, to remove a case that is already handled by refusing the combination.
- **Let one of them win silently when both are set.** Whichever wins, one of the two things the person configured is ignored without a word, and it is the kind of mistake found weeks later in an export that lacks the file.
- **Fall back to the example when the configured store is missing.** That is the failure this decision exists to remove: an answer about nobody's printer, given because a drive letter changed.
- **Call any folder with a `machines.json` a store.** Then a wrong path that happens to hold one is read as the user's record. The marker costs one small file.
- **Have `init` copy the example in.** The user would own six parts and three machines they have never seen, and an assistant would plan from them.
- **Give `--measurements` a default.** `keep` would hand one machine's measured calibration to another; `drop` would silently discard a measurement from someone who is in fact copying their own record. Neither is the tool's call.
- **Extract with `zipfile.ZipFile.extractall`.** By its documentation it strips a drive letter, leading slashes and `..` from a name and writes the file under the target anyway. That repairs a hostile or damaged archive in silence; here it is refused.
- **Compress the archive, or use tar.** Stored entries keep the archive's bytes from depending on the compression library, and the files are small. A tar archive carries links, owners and modes, each one more thing to refuse; a zip opens on Windows with no tool.
- **Restore over an existing store, merging.** Which file wins is a decision about the user's records that an archive cannot make. An empty folder has no such question.

---

## ADR-0014 — plan-build lives here: a read-only build preview that reads ProjectBINGO's refusal list on every run and declines when it cannot

**Date:** 2026-12-16
**Status:** accepted. A category that is on the list but not refused network-wide is shown with the list's own stance and does not decline a preview: Benji's choice, made 2026-12-16, of the two readings below (see "A listed category that is not refused").

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`, section 14) names a skill, `plan-build`: before anything is bought or printed it shows what the build needs and what is on hand, what must be bought and from where, the tools and skills the build assumes, an estimate of print time and filament, every step that carries a hazard, and any refusal category the project declares. The same section makes it the place where the refusal taxonomy is applied at design time: it keeps no copy of the list, reads ProjectBINGO's `v3/specs/REFUSAL-CATEGORIES.md`, shows that file's hash, and declines when the file cannot be read or its table is not in the expected form. Row A3 of section 19.1 and threat T17 ask for two tests of it: a well-formed but misspelt category (`weapons.firearm`) is declined, and with the spec missing every project is declined.

No `plan-build` existed in any repository, so neither test could be written. The plan does not say which repository owns it. Row A3 lists OpenBuildCore, Oh-Ben-Claw and Accelerapp as places it was looked for.

Everything the preview joins is already here: what a build needs against an inventory (`scripts/advisor.py`), the shopping list with the hints a manifest's author wrote down (`scripts/sourcing.py`, ADR-0012), the manifest's steps, hazards, tools and skills (`scripts/validate.py`, ADR-0008), and the declared categories (ADR-0007).

**Decision.**

1. **`plan-build` lives in OpenBuildCore**, as `scripts/plan_build.py`: a function, `preview()`, and a command line. An assistant that wants it calls this; nothing here depends on an assistant. It reuses `advisor.evaluate()` and `advisor.sourcing_export()` and copies neither.

2. **It is a read.** It opens no file for writing and no connection. A test runs it with every write and every socket refused.

3. **The refusal list is read from ProjectBINGO's spec on every run, and no copy is kept here.** The default path is the sibling checkout, `../ProjectBINGO/v3/specs/REFUSAL-CATEGORIES.md`, found the way `advisor.DEFAULT_PARTS` finds OpenPartsCore; `--spec` names another. There is no fallback. What this repository does hold is the form it expects, which is not the list: one table headed `category id | covers | default network stance`, each row with one id in backticks, and a stance that is exactly `refuse network-wide`, or starts with `refuse unless` or `node opt-in`. A file with no such table, two of them, a row that does not fit, an id listed twice, or a stance in any other words is "not in the expected form". Nothing is repaired and no row is dropped: a row left out in silence would read as a category permitted.

4. **The preview shows which list it read**: the path and a SHA-256 taken over the file with CRLF line endings read as LF, which is the file as committed. Measured on this PC: the Windows checkout of ProjectBINGO `ecf3a8a4` has CRLF endings, and the hash taken this way equals the hash of `git show ecf3a8a4:v3/specs/REFUSAL-CATEGORIES.md`.

5. **A preview is declined, with every reason in the returned result**, when:
   - the list cannot be read or is not in the expected form (`refusal-list-unreadable`). This declines every project, one that declares `none` included: the check is never skipped;
   - the manifest does not pass `validate.check_project` (`manifest-invalid`, with the validator's errors);
   - the project declares a category the list refuses network-wide (`category-refused-network-wide`);
   - the project declares an id that is neither on the list nor `none` (`category-not-on-list`, naming the id). An id the list does not hold may be a misspelling of one it does;
   - nobody declared anything and the project is not the catalogue's (`no-declaration`).

   A declined preview holds the reasons and the refusal block and nothing of the build. The command exits 0 for a preview, 1 for a decline and 2 for a request it could not read.

6. **Who declared what.** A list in the manifest is the declaration, wherever the file came from. With no list (absent or null), only this repository's catalogue has said anything: a manifest loaded by id from `data/projects` that is version 0, or version 1 with `trust: catalogue`, declares `none` by being there (ADR-0007, ADR-0008). Whether a manifest came from the catalogue is the caller's knowledge (`from_catalogue`), never the file's claim: a file given by `--manifest` that says `trust: catalogue` and lists nothing is declined, and so is a shipped manifest given by its path.

7. **What a manifest cannot supply is reported as not recorded, with the reason, and never estimated.** Print time: ADR-0005 forbids modelling it from a part's size, and no manifest carries a slice record. Filament mass: `advisor.MASS_BASIS`. Hazards, tools and skills of a version 0 manifest: it has no such fields, and "no record" is worded so it cannot be read as "no hazard". A version 1 manifest's `tools` and `skills` are shown as written, and a null is shown as none named.

8. **The dates are the caller's.** `as_of` and `max_age_days` are required, as in ADR-0012. The preview never reads the clock.

9. **CI checks ProjectBINGO out beside this repository**, as it does OpenPartsCore, with a sparse checkout of `v3/specs` only (the repository is public; the rest of it is not needed). A guard step fails the job if the spec is absent. The tests that read the real list, and the one that previews every shipped project, skip on a person's machine when either sibling is missing and fail on a CI runner, the rule `tests/test_catalogue_agreement.py` set. The tests' own tables use made-up ids under `example.`; the tests that read the real list take every id from the file.

**A listed category that is not refused.** The plan names two declines for a declared category: refused network-wide, and not on the list. It is silent on a category that is on the list with another stance (in ProjectBINGO's file today those are the "refuse unless node opts in ..." and "node opt-in" rows). Those stances are about which node of a network takes a job, and a preview on one person's bench has no node to ask. Such a project gets its preview, with the category, what it covers and the list's stance shown word for word. The other reading, declining anything that is not `none`, is stricter than the plan and would stop a build a person may make at home. Benji chose the first on 2026-12-16. The rule is one function, `listed_category_decline()` in `scripts/plan_build.py`, and one test holds it.

**Consequences.** Measured on 2026-12-16 with OpenPartsCore `24e42ace` and ProjectBINGO `ecf3a8a4` beside this repository:

- All eleven shipped projects get a preview. Each declares `none` through the catalogue; none lists a category of its own.
- ProjectBINGO's list reads as nine categories, four of them refused network-wide. Its file calls itself "Version 0.1 — DRAFT, unreviewed". This repository checks against whatever the file says and shows its hash; it does not decide which version of the list is the right one, and nothing here pins one.
- Eight of the eleven manifests are version 0, so their previews say hazards, tools and skills are not recorded. Five previews name a part to make, and each says its print time and filament mass are not recorded.
- A change to the table's form in ProjectBINGO turns this repository's CI red until the reader here follows it. That is the intended direction of failure: the other one is a list nobody is reading.
- ADR-0007 declined to validate ids against a list inside the validator, because that needs a copy. This does not reopen it: the validator still checks coherence only, and the check against the list happens where the list can be read. The plan's C1 wording that ADR-0008 left "to be reconciled" is answered by the plan's section 14, which puts the check in `plan-build`.

Not in this change: an MCP tool, or any wiring into Oh-Ben-Claw; the size and model-exists checks of the plan's row A2; an estimated filament mass or print time; a signature or a pinned hash for the list; any decision about a node's opt-in.

**Alternatives rejected.**

- **Put `plan-build` in Oh-Ben-Claw.** The assistant would have to re-read manifests, inventory and hints that this repository already reads and validates, or call this repository for each and join them itself. The join is data, and it belongs with the data.
- **Keep the list here as an enum, or generate one.** ADR-0007's reason stands: a copy drifts while looking authoritative, and ProjectBINGO's spec says the list grows by a revision of the spec.
- **Read an id that is not on the list as permitted.** `weapons.firearm` is one letter from an id the list refuses network-wide.
- **Skip the check when the list is missing, with a warning.** A warning is not in the result an assistant acts on, and a missing sibling checkout is the ordinary state of a fresh clone.
- **Tolerate a stance the reader does not know, as "not refused".** A reworded refusal would then pass.
- **Believe the manifest's `trust` field.** ADR-0008 already says it is a claim a file makes about itself.
- **Default `as_of` to today.** The same preview would then give different freshness on different days (ADR-0012).
- **Have the preview return upload files too.** Those are the sourcing export's, and a preview that carries files invites saving them before the person has agreed to the build.

**Amendment, 2026-12-16: an MCP tool, `plan_build`.** The line above that leaves an MCP tool out was true of the change that wrote it. `obc_mcp/server.py` now has one tool for the preview, `plan_build(project_id, as_of, max_age_days)`. Its answer is what `preview_file()` returns for that project with `from_catalogue` true, which is what the command line prints with `--json`. Decisions 1 to 9 stand. What the tool adds to them:

- **It takes a project id, and nothing that names a file.** Decision 6 makes `from_catalogue` the caller's knowledge. The tool says it of every project it previews, so it may only preview a file it found in the catalogue itself. `catalogue_manifest()` in `scripts/plan_build.py` is that lookup, and the command line now uses it too, so one function decides what "the catalogue's" means: an id of a project id's form (`validate.PROJECT_ID_RE`) whose file is in `data/projects`. A path, a file name, or an id in another case is not an id. A manifest from anywhere else stays `--manifest` on the command line, where its missing declaration is declined.
- **An id the catalogue does not hold is a tool error, not a decline.** It names the id and the ids there are. A decline is an answer about a project, and no project was read.
- **No argument names the refusal list.** A caller that names its own list has a way round the check. The list is the sibling checkout of decision 3, or the file the environment variable `OBC_REFUSAL_SPEC` names. That variable is the server's `--spec`, set by whoever starts the server, as `OPC_DIR` is its `--parts`. It is needed because a tree may keep ProjectBINGO elsewhere: OBC Master has it at `distribution/ProjectBINGO` and this repository at `registry/OpenBuildCore`, so the sibling path does not exist there.
- **A variable that is set is the only place looked.** A file it names that cannot be read declines every preview, although the sibling checkout may be readable, and an empty value is a path that cannot be read. This is decision 3's "no fallback", kept for the variable: a fallback would preview against a list other than the one the server was told to read.
- **With the list missing or not in the expected form, the tool's answer is the decline of decision 5**, for every project. It is not an exception, and there is no call of the tool that returns a preview without the list having been read: the tool has one path to a result, through `preview_file()`.
- **A preview carries `data_source` (ADR-0013) and a decline does not.** A preview was judged against the inventory and the machines. A decline holds nothing of the build, so it holds nothing computed from either.
- **What is an error and not a decline:** an unknown id, a store that is misconfigured (ADR-0013), and, for a project that would otherwise be previewed, a date that is not one. The command line exits 2 for the same three.
- **The tests call the tool as a plain function** against a stand-in for the MCP SDK (`load_server` in `tests/test_store.py`), so they run on CI, which installs no SDK. One of them is decision 2's test, with every write and every socket refused, run through the tool.

Not in this amendment: any wiring into Oh-Ben-Claw, which gives each imported tool a risk class in its own configuration and has none for this one.

---

## ADR-0015 — The inventory gets a version 1: a line says how its part was identified and whether its count is a count

**Date:** 2026-12-18
**Status:** accepted. Nothing writes a version 1 inventory yet: this change adds the schema, the readers and their tests. The shipped example's lines carry no evidence, because nothing in it was scanned, and every evidence value in the tests is invented.

**Context.** OBC Master's electronics design studio plan (`docs/electronics-design-studio/PLAN.md`) gives this repository contract C3, "Inventory item with evidence, and inventory proposal": a part id, or `unidentified` with candidates; a quantity marked counted or estimated; a location; a list of evidence (kind, source image hash, scan record id, decoder and version, raw value); a confidence class; a history. It says how the change arrives: "The inventory schema is closed and at schema version 0 today, so this arrives as a new schema version". ADR-0013 built the store and left this schema out by name.

A version 0 line is a part id and a number. It cannot say that a part was guessed from a marking, that a count is the number printed on a bag months ago, or that a thing in a drawer has no name yet. The plan's section 9.2 needs all three: its matcher is to show an `inferred` item apart, as "probably have", and it marks a count estimated unless the user gives it.

**Decision.**

- **The file's `schema_version` picks the rules, and there are two: 0 and 1.** Any other value is refused by name, and so is a version that is not a JSON integer (`"1"`, `1.0`, `true`). `scripts/validate.py` refuses a file with no version. `scripts/advisor.py` reads such a file as version 0, as it did before this change. A file in which any object holds a key twice gives no reader a document, in either version: a person reading it and the parser would take different values, and a second `schema_version` could otherwise choose the more lenient rules.
- **Version 0 keeps its files and its meaning, and is checked more strictly.** `schema/inventory.schema.json` and `example/inventory.json` are not touched, and `store.py init` still writes a version 0 inventory. That schema file was not the validator's definition of version 0 before this change and is not now: it is closed and has no upper bound on `qty`, while the validator accepts a field it does not know on a version 0 line and now has the bound. Nothing here turns a version 0 file into a version 1 file. The validator now also refuses a version 0 file in which a key is written twice, a `schema_version` that is not a JSON integer (`0.0`, `false`), a `qty` of `true`, a `qty` above 1,000,000 (the bound a version 1 count has, for the same reason), and a line that holds a field only version 1 has (`item_id`, `candidates`, `confidence`, `bin`, `quantity`, `evidence`, `history`): by version 0's rules an `inferred` line would read as a part the owner has, and any line's count as 1. The validator and the advisor ask one function what is wrong with a version 0 line, so the advisor refuses a line the validator refuses. Before this change it stopped with a Python error on a line that was not an object or had no `part_id`, and read a `qty` of `-3` or `"5"` as a number. A fraction of 1 or more is still accepted as a `qty` and still read as its whole part.
- **The validator is the definition (ADR-0008, ADR-0011).** The version 1 rules are tables in `scripts/validate.py`; `schema/inventory.v1.schema.json` is generated from them by `python scripts/validate.py --write-inventory-v1-schema`, and a test fails when the file and the tables differ. Every object is closed, every field is written out, a field with nothing known is `null`, and an empty array is refused in favour of `null`.
- **A line is the unit, not a part.** Each line has an `item_id` that no other line has. Two bags of one part are two lines, each with its own evidence, and a reader adds their counts.
- **A line names a part, or names none and claims nothing.** `part_id` is a registry part. When it is `null` the line is unidentified: `candidates` may list registry parts it might be, and `confidence` is `null`. A line that names a part has no candidates and has a confidence class.
- **Three confidence classes, spelled as the plan's section 9.2 spells them:** `decoded_label`, `inferred`, `confirmed_by_user`. A `decoded_label` line must hold a `distributor-label` evidence entry. An `inferred` line must hold a `module-match`, `marking-ocr` or `lcr-measurement` entry; a plain `picture` does not make one. A `confirmed_by_user` line needs no evidence. The file cannot show who set that class: the plan's rule that only a person's confirmation produces it binds whatever writes the file, which is not built.
- **`quantity` is a `count` and a `method`.** The count is a whole number from 1 to 1,000,000; the upper bound keeps the sum a reader makes over a part's lines a number it can print. The method is one of `counted-by-user`, `read-from-label`, `estimated-from-picture` and `weighed`, and a count is an estimate unless its method is `counted-by-user`. A `read-from-label` count needs a `distributor-label` evidence entry on the same line. `bin` is a plain flag that says the line is a container of loose parts.
- **An evidence entry shows what its kind rests on.** The fields are `kind`, `image_sha256`, `scan_record` (an id and a SHA-256), `decoder` (a name and a version) and `raw_value`. Which of them may not be `null` depends on the kind, by one table: a label needs its decoder and its raw value, a module match needs its image and its decoder, a picture needs its image. `scan_record` is never required, because the scan record (contract C5) is not built; its id takes this file's own id pattern until that contract gives one.
- **A raw value is quoted evidence and is confined, not cleaned.** It is 1 to 1024 characters of printable ASCII. It is the one text in the file that may hold a link or a script tag, because it records what a label said and a label may say anything. Every other text is refused if it holds a script tag, a link in one of the forms the validator knows (a scheme followed by `://`, `www.`, `javascript:`, `vbscript:`, `mailto:`, `data:` with a media type, `file:/`), a line break, or a character on the validator's list of what does not show: Unicode's control, format, surrogate and private-use characters, the code points it has not assigned, its line and paragraph separators, and a list of blank fillers. The link check is the one the manifests use and does not recognise a bare host name, and the list of unseen characters is not all of Unicode, so neither is a promise that a text is safe to show. No reader in this repository returns a raw value: the advisor does not print one and the MCP tool's answer holds none, so text read off a label does not reach a model through this server.
- **History is a list of events, oldest first.** An event is a moment (`YYYY-MM-DDTHH:MM:SSZ`, which must be a real date and time) and a short text.
- **One reader, `advisor.read_inventory`, and it reads a version 1 file only when the validator accepts all of it.** It reads a version 0 file only when every line passes the validator's version 0 line check. It returns what is owned (lines of class `confirmed_by_user` and `decoded_label`), what is probably had (`inferred` lines, never counted as owned), how much of each owned count is an estimate, and the unidentified lines. `advisor.py inventory` shows the three groups apart; with `--json` it prints the owned lines alone and says on stderr how many lines it left out. A refusal names at most ten problems and counts the rest, and a message quotes a value from the file in ASCII and cut short, so a file cannot write a message as long as itself. The MCP tool `inventory` returns `schema_version`, `qty_estimated` on each item (`null` for a version 0 file), `probably_have` and `unidentified`. `plan_build.py` exits 2 with the reason on an inventory the reader refuses. One refusal keeps its older form: a version 0 file that names a part outside the registry ends `advisor.py` and `plan_build.py` with the advisor's message and status 1, as it did before.

**Consequences.** A distributor's 2D label holds control characters as separators, and a raw value refuses them, so the decoder that reads such a label has to write them in a printable form; which form is that decoder's decision and is not made here, and nothing in this repository checks it. Which characters count as unseen follows the Unicode tables of the Python that runs the check: a code point those tables do not assign is refused, so a character Unicode adds later is refused by a Python that does not know it yet and judged by its category by one that does. A text made of nothing but combining marks is accepted. `what-can-i-build`, `gaps` and `plan-build` count an estimated quantity as the number it gives and do not yet show the "probably have" group: only the `inventory` command and tool do. A `decoded_label` line counts as owned at the count on its line, and the file cannot show whether the present quantity was asked for, as section 9.2 says it is.

Not in this change: the inventory proposal and applying it (the second half of contract C3), anything that writes a version 1 file, a migration from version 0, the pointer from an unidentified line to a draft part record (section 9.5), and any wiring into Oh-Ben-Claw.

**Alternatives rejected.**

- **Add optional fields to version 0.** Version 0 is closed, and a line with a guessed part would read as owned to every reader that knows only `part_id` and `qty`.
- **A version on each line.** One file would then hold lines under two sets of rules, and a reader would have to decide what a mixed file means.
- **Read the valid lines of an invalid file.** The answer to "what can I build" would then rest on part of a file with nothing saying which part. Version 0's README line already says an inventory that cannot be resolved is refused rather than half-understood.
- **Clean a raw value** by dropping what is not printable. The entry would then hold text no decoder produced, under a name that says it is what the decoder gave.
- **Return raw values from the MCP tool.** A label is text written by whoever printed it, and a tool answer is read by a model.
- **Count `inferred` lines as owned.** The plan keeps them apart, and a build planned on a guessed part fails at the bench.

---

## ADR-0016 — An inventory proposal is a file of changes tied to one inventory file, and its preview writes nothing

**Date:** 2026-12-18
**Status:** accepted. Nothing applies a proposal: this change adds the file, its validator, a preview and their tests. Nothing writes a version 1 inventory yet, and no proposal has been made from a scan. The shipped example's lines carry no evidence, and every evidence value in the tests is invented.

**Context.** ADR-0015 built the first half of contract C3 of OBC Master's electronics design studio plan, the inventory item with evidence, and left the second half: "A proposal is a diff that a person confirms before it is applied." The plan gives the two steps two risk classes. `propose` is "An inventory proposal". `inventory_write` is "Applying a confirmed proposal", approved "Per proposal, with the diff and its evidence", with "Silent writes" forbidden.

A person can confirm only what they are shown. So a proposal has to be a thing that can be shown whole, and what is shown has to be what would be applied, to the file it was shown against.

**Decision.**

- **A proposal is its own file with its own `schema_version`, and there is one version: 1.** A file with no version, a version that is not a JSON integer and any other version are each refused by name. It is read by the strict read ADR-0015 gave the inventory: a file that is not UTF-8, is not JSON, is not an object at the top, nests too deeply to parse, or holds a key twice in any object gives no document.
- **The validator is the definition (ADR-0008, ADR-0011, ADR-0015).** The rules are tables in `scripts/validate.py`; `schema/inventory-proposal.v1.schema.json` is generated from them by `python scripts/validate.py --write-inventory-proposal-v1-schema`, and a test fails when the file and the tables differ. Every object is closed and every field is written out.
- **The proposal says what it is and what it is for:** `proposal_id`, `made_at` (a real moment in UTC), `made_by`, `inventory_sha256`, a `note` that may be `null`, and `changes`. `made_by` is a claim, as a line's confidence class is: the file cannot show who wrote it.
- **A change is an `op`, an `item_id`, an `item` and a `reason`.** The op is `add`, `change` or `remove`. An add and a change carry the whole line as it would be, and the line's `item_id` is the change's; a remove carries `null`. One proposal names an `item_id` in one change, so a line cannot be removed and put back under its id in one proposal.
- **A carried line is the inventory's line, by the same table and the same rules.** The proposal's tables hold the inventory's `item`, `quantity`, `evidence`, `scan_record`, `decoder` and `event` entries themselves, not copies. The proposal's checker is a subclass of the inventory's: it inherits the walk, the rules for a line and the scan of every string, and adds the rules for a change. A line the inventory would refuse is refused in a proposal with the same message, but for the file's name, where the line is and the words "a proposal" where the inventory's message says "an inventory". Every string in a proposal is held to the inventory's rules for strings, and only an evidence entry's raw value may hold a link or a script tag.
- **A proposal holds at most 200 changes.** One over the limit is refused with that one message and is not walked, because a person reads every change before confirming.
- **A proposal is tied to the exact inventory file it was made against.** `inventory_sha256` is the SHA-256 of that file's bytes, and a proposal is laid only over a file with that hash. Any change to the file since, a line the proposal does not name or a different line ending included, puts the proposal out of date. The files are checked first: an inventory or a proposal that does not pass the validator is refused for its own problems, and the hashes are compared only when both pass. A proposal that is out of date is then refused for that alone, with the first 12 characters of both hashes, and is made again from the file as it is. The read that parses the inventory hashes the same bytes it parses.
- **Laid over an inventory, a proposal is held to four more rules**, in `validate.proposal_outcome`. An add names an `item_id` the inventory does not hold; a change and a remove name one it holds. A change changes something. A change keeps the line's history: the events already there stay as they are, in order, and new ones follow them. Added lines follow the lines already there, in the proposal's order, and a changed line stays where it was. Every broken rule is reported, and a proposal with one gives no lines: half a proposal is laid over nothing.
- **Only a version 1 inventory takes a proposal.** A change names a line by `item_id`, and a version 0 line has none.
- **The preview is `scripts/proposal.py`, and it is a read.** `python scripts/proposal.py <proposal.json> [--inventory F] [--json]` shows each change (an added or a removed line, and for a changed line each field that differs, before and after) and the parts whose owned and probably-have totals move. `--json` gives the preview as data: each change with the line before and after, the totals that move, and what would be held after. The text writes every hash whole, so two evidence entries that differ never read the same. With no `--inventory` it reads the inventory the other commands read (ADR-0013). It opens no file for writing. One test reads both files and the folder's listing before and after; another watches the interpreter's own record of a preview, a refusal and the command line, and finds no file opened to write and nothing removed, renamed, made or started. It exits 0 on a preview, 1 on a refusal and 2 when the settings name no usable inventory (`store.StoreError`: a store folder that is missing or is not a store, a path that is not a full path, two settings that contradict each other).
- **What a proposal would make is checked as an inventory before it is shown.** The rules above are meant to make a refused result impossible; if one ever comes out, the preview is a refusal that says the fault is in the check.
- **A preview shows no raw value.** Each evidence entry is shown with the length and the SHA-256 of its raw value in place of the text, in the lines before and the lines after, as data and as text. A raw value is what a label said, and a preview is read by a person and may be read by a model (ADR-0015).
- **A refusal is the count of the problems and the first ten of them**, and holds no line and no holdings.

**Consequences.** The tie is to bytes, not to meaning. Saving an inventory again with another layout or other line endings puts every proposal made against it out of date, and so will applying any one of two proposals made against the same file, once something applies them. That is the cost of the property wanted: what was shown is what would be applied. A set of more than 200 changes is several proposals, each made against the file the one before it left.

The hash ties a proposal to an inventory file. It does not say who made the proposal, and it is not a record that anyone confirmed it; what a confirmation is, and what it names, belongs to the step that applies one. A preview reads the inventory at one moment, and a step that applies a proposal has to check the file again at the moment it writes.

Only a line's history is protected from a change. A change may give a line another part, another confidence class or other evidence, held to the inventory's rules for a line, and a remove drops a line with its history. The preview shows each of those, before and after, and it is the person reading it who decides.

`advisor.read_inventory`'s grouping of a version 1 file is now a function of the document, `advisor.held_in_v1`, so the preview's "held after" is what the reader would read from the file a proposal would make; a test writes that file in a temporary folder and compares the two. The namespace list is written in one more generated file.

Not in this change: applying a proposal and anything else that writes a version 1 inventory; a record of who confirmed what; making a proposal from a scan; the plan's refusal of a dimension from a bench that is not Verified as an input to a proposal; a migration from version 0; an MCP tool for the preview, so the server keeps its ten tools; and any wiring into Oh-Ben-Claw.

**Alternatives rejected.**

- **Tie each change to its line.** Each change and remove would carry the hash of the one line it was made against, so an edit elsewhere would not put a proposal out of date. That needs one fixed way to write a line before hashing it, and it lets a proposal be applied to a file its reader never saw whole: the totals a preview showed could be wrong by the time it is applied.
- **No tie.** A change would then overwrite a line that was edited after the proposal was made, with nothing saying so.
- **A patch of fields.** A change that lists only the fields it alters is shorter, and the line it would make exists nowhere until something computes it, so the validator could not check that line as written and a reader would have to trust the merge.
- **A whole new inventory as the proposal.** The changes would have to be worked out by comparing two files, a removed line would be an absence, and no change would have a reason.
- **Several changes to one line in one proposal.** The order would then carry meaning, and a line could be removed and added back without its history.
- **Show raw values in the preview.** A person confirming a label read may want the text. It is in the proposal file for a person who opens it, and it stays out of any answer a model may read.

---

## ADR-0017 — A proposal is applied whole to the inventory in the store, confirmed by its file's hash, and each apply can be undone

**Date:** 2026-12-18
**Status:** accepted. This change adds `scripts/apply_proposal.py` and its tests, the first code that changes an inventory in a store, and amends ADR-0013's list of what a store holds. No MCP tool applies a proposal, nothing in Oh-Ben-Claw calls this, and no proposal has been made from a scan.

**Context.** ADR-0016 made the inventory proposal and a preview that writes nothing. It left "what a confirmation is, and what it names" to the step that applies a proposal, which "has to check the file again at the moment it writes". Section 15.2 of the studio plan names that step `inventory_write`, "Applying a confirmed proposal", approved "Per proposal, with the diff and its evidence", with "Silent writes" forbidden, and gives it as reversible: "Yes, from the proposal's diff". Section 9.2 has inferred entries "confirmed one by one". ADR-0013 gave the files in a store fixed names.

**Decision.**

- **An apply is `python scripts/apply_proposal.py apply <proposal.json> --confirm <sha256>`, run by a person at the command line.** There is no MCP tool for it. `--json` gives the answer as data.
- **The confirmation is the SHA-256 of the proposal file's bytes**, which the preview prints in the command it ends with. It names what was previewed, not a proposal id or a path: a file changed after its preview has another hash and is refused. It is 64 hexadecimal digits in either case, and anything else is refused before a file is read. A confirmation that is not the file's hash is refused without the hash it should have been, so a confirmation is copied only from a preview, which shows what it confirms.
- **A proposal is applied whole** (Benji's choice). Every change in it is written, or none is. To leave a change out or correct one, the proposal is made again and previewed again, and the new file has a new hash. Confirming inferred entries one by one is left to the confirmation screen still to be built, which can make the proposal of the entries a person accepts.
- **The only inventory written is the one in the store `OBC_STORE` names.** A file `OBC_INVENTORY` names is refused, the example is never written, and no option names another file. That inventory must be version 1, since only a version 1 inventory takes a proposal (ADR-0016). `store.py init` still writes version 0 and nothing converts it, so a version 1 inventory is in a store only when a person has put it there.
- **What the preview checked is checked again when the apply runs.** The proposal is laid over the inventory by the preview's own code, so a problem a preview would show refuses the apply. The inventory's bytes are read and hashed again after that, and once more just before the replace, and the proposal file's bytes are read and hashed again before they are kept. A change to either file that one of these reads finds refuses the apply.
- **The new inventory is written beside the old one and moved over it.** It is written as `inventory.json.new`, read back by the validator and compared by hash with what was meant, then moved over `inventory.json` with one rename, so the inventory is never a part-written file. It is written as two-space JSON in UTF-8, characters as they are, with a final newline. Its text comes from this code and from the inventory and the proposal, which the validator has accepted, and the validator refuses text UTF-8 cannot hold, so it always encodes.
- **`inventory.json.new` is the lock.** It is made before anything else is written, and only when no such file is there; an apply or an undo that finds one is refused. From the replace until the record is written, the folder without its record refuses them in the same way. A name counts as there when it is a link that points at nothing: each file this tool makes is looked for before it is opened, because on Windows an open that makes a new file follows such a link and makes the file it points at, wherever that is.
- **Each apply is kept in its own folder, `applied/N`,** where N is one more than the highest number in `applied/`, or 1. It holds the proposal as it was confirmed (`proposal.json`), the inventory as it was, its bytes unchanged (`inventory.before.json`), and, written after the replace, `record.json`: `schema_version` 0, the proposal's id, the SHA-256 of the proposal, of the inventory before and of the inventory after, and the moment of the apply in UTC.
- **`undo` puts back the inventory as it was before the latest apply not yet undone.** Without `--confirm` it shows what it would put back and writes nothing. With `--confirm` and the SHA-256 of the inventory as it is now, which the shown undo prints, it writes the kept copy back by the same route as an apply and marks the folder with `undone.json`. It puts back the kept bytes rather than working the diff backwards, so the inventory is as it was, byte for byte. It is refused when the inventory's hash is not the one that apply left, since putting the old file back would throw away whatever changed it since; when the inventory no longer passes the validator; and when the kept copy does not pass it or does not have the hash its record gives. Undoes go back one apply at a time, newest first.
- **What this code did not leave in the store stops both commands until a person has looked.** A name in `applied/` that is not a numbered folder (a link is not one), an `inventory.json.new` left behind, and a latest folder without its record or with one that does not read as one each refuse every apply and every undo made with `--confirm`. The latest folder's record is read every time, undone or not, and an undo reads the record of the folder it takes.
- **A refusal leaves the inventory as it was** and removes what the run made, last made first; what cannot be removed is named first in the refusal. The command exits 0 when it applied, undid or showed, 1 when it refused, and 2 when the settings name no store to write in, or when the inventory was replaced and the record or the undo's mark could not be written. That message says what the inventory now is, and what a person has to write or move.

**Consequences.** A folder with its record is an apply that happened, since the record is written only after the replace. A folder without one is a run that stopped part way. If the folder holds no `inventory.before.json`, the run stopped before the replace. If it holds one, the inventory is as it was when its SHA-256 is that copy's; otherwise the replace happened, or something else has changed the inventory since.

The confirmation binds content, not a person. The store records what was applied and when, not who confirmed it.

The lock binds this tool only. An editor or another program that writes `inventory.json` between the last check and the replace, which follow each other directly, has its write replaced. Nothing else in this repository writes that file except into a new, empty store (`store.py init` and `restore`). In the same way, a link that points at nothing, put where a file is about to be made after the look and before the open, is followed on Windows; a file put there in that moment is not written over.

Nothing is synced to the disk before the rename (there is no fsync). A program that stops at any point leaves the old inventory or the new one, but a power cut soon after an apply can, on some file systems, lose it or damage the file.

An apply writes the inventory in its own layout, so a file a person wrote with other spacing or line endings changes layout at its first apply. The kept copy holds the bytes as they were, and an undo puts those back.

`store.py export` takes `applied/` with the rest and `restore` puts it back, so the history of applies goes with the inventory, and a restored store can still be undone. Nothing in this repository removes the folder of an apply that happened. A person may move one out: a gap below the highest number is not filled, and the highest one, moved out, frees its number for the next apply.

This amends ADR-0013: besides `store.json`, `inventory.json` and `machines.json`, a store holds `applied/` once a proposal has been applied, and `inventory.json.new` while an apply or an undo runs.

Not in this change: an MCP tool, and any wiring into Oh-Ben-Claw; a record of who confirmed; confirming changes one by one; a migration from version 0; flushing to the disk. An MCP tool, when it comes, meets Oh-Ben-Claw's gate as read on its main on 2026-12-18: `inventory_write` is asked for on every call; Telegram and Slack each get the approval as one message, which Telegram limits to 4096 characters; the audit chain records the decision and not who made it; and in enforce mode the taint check refuses an argument that repeats text an OpenBuildCore tool returned, as a hash copied from a preview that an OpenBuildCore tool returned would.

**Alternatives rejected.**

- **Confirm each change.** A person would keep or drop changes one at a time. Benji chose a whole proposal: what is applied is then the file that was previewed, and a selection is a new proposal with a preview of its own.
- **Confirm by the proposal's id, or by a yes.** Neither names content, so a proposal file edited after its preview would be applied as edited.
- **Print the hash it should have been when a confirmation does not match.** The refusal would then be a second place to copy a confirmation from, one that shows no changes.
- **Write the inventory in place.** A run that stopped part way would leave a file that is neither inventory.
- **An undo that is a reverse proposal.** The inverse of each change would be worked out and laid over the inventory: a second computation that has to agree with the first, and one that gives the content back but not the bytes. The kept copy gives both.
- **An MCP tool now.** An approval in Telegram could not show a long proposal, and in enforce mode the taint check would refuse the confirmation; both want a design of their own.

---

## ADR-0018 — A new store starts with an empty version 1 inventory

**Date:** 2026-12-18
**Status:** accepted. `store.py init` now writes a version 1 inventory with no items, so a store it makes takes a proposal. This amends ADR-0015 and ADR-0017, which say `init` still writes version 0; their texts are left as they were. Nothing converts a version 0 inventory already in a store.

**Context.** Only a version 1 inventory takes a proposal (ADR-0016), and the inventory an apply writes must already be version 1 (ADR-0017). ADR-0015 left `store.py init` writing `{"schema_version": 0, "items": []}`, so a new store refused every proposal, in the preview and in the apply, until a person copied a version 1 inventory over the one `init` wrote, as the README told them to. No test applied a proposal to the inventory `init` writes: the one test that tried checked that it was refused, and the tests that apply one write their own inventory over it first.

**Decision.**

- **`init` writes `{"schema_version": 1, "owner": null, "note": null, "items": null}`.** Version 1 writes every field out and refuses an empty array in favour of `null` (ADR-0015), so the validator refuses `"items": []` and refuses a file without `owner` or `note`. A new store knows neither, and `init` writes no owner (ADR-0013). The file is written as an apply writes an inventory (ADR-0017), so the two give the same bytes for the same document.
- **The marker stays at version 0.** It tells a store from a folder that merely exists (ADR-0013). This change adds no file to a store, and the inventory names its own version.
- **Nothing converts a version 0 inventory.** One already in a store stays as it is: the readers take it as before, and a proposal still refuses it.

**Consequences.** A test makes a store with `init`, then previews, applies and undoes a proposal on it, and the undo leaves the inventory's bytes as `init` wrote them. A second test adds a line and then removes it, which leaves the same bytes, because an apply writes an inventory with no lines as `init` does. The README's walk-through still copies `example/inventory.v1.json` into the new store, because the example proposal was made against that file. The MCP server's `inventory` tool reports a new store's `schema_version` as 1 where it reported 0; its lists are empty either way. The test that a version 0 inventory is refused now writes by hand the document `init` wrote before this change.

Not in this change: a converter from version 0; any change to `schema/inventory.schema.json`, `example/inventory.json`, the marker, `export` or `restore`.

**Alternatives rejected.**

- **A converter from version 0.** A version 1 line that names a part must give a confidence class and a count method, and the validator refuses `null` for either, while a version 0 line has no field for either (ADR-0015). A converter would have to make both claims for every line it converts. It would also be the first code besides an apply and its undo to rewrite an inventory already in a store (ADR-0017).
- **An option on `init` to write version 0.** A store made with it could take no proposal, and the tests that want a version 0 inventory in a store write one by hand.
- **Raising the marker to version 1.** `store.py` has refused a marker version it does not know since it was added, so every earlier copy of it would refuse a new store, though a new store holds the same two files as before.

---

## ADR-0019 — An inventory proposal is made from lines a person types: a count is counted, and the file is written outside every store

**Date:** 2026-12-18
**Status:** accepted. `scripts/make_proposal.py` makes a version 1 proposal (ADR-0016) from a text file of typed lines and writes it to a new file, which the preview and the apply (ADR-0017) then take as they take any proposal. It is the first code that makes a proposal; the example proposal was written by hand. No proposal is made from a scan or a picture yet.

**Context.** An inventory in a store changes only by a proposal (ADR-0017), and the only proposal so far was written by hand, so a person who had counted a drawer had to write JSON: every field of every line, the inventory's SHA-256 and an id. The studio plan says only a person's confirmation produces `confirmed_by_user` (section 9.2), so the first maker is the one whose source is a person: lines typed after counting, or after using parts up. A version 1 count has one of four methods, and a count is an estimate unless its method is `counted-by-user` (ADR-0015); no method says that a person estimated. The validator lets an inventory hold two lines of one part, at one place or at two.

**Decision.**

- **One change to a line, in three shapes.** `add | <part id> | <count> | <empty, or bin> | <location> | <note>` adds a line of a part in the parts registry. `count | <item_id> | <count> | <reason>` sets how many a held line holds. `remove | <item_id> | <reason>` takes a held line off. Fields are split at `|` and lose the spaces around them, so no field holds a `|`, and a field after the required ones that is empty or left off is `null`. Blank lines and lines starting with `#` are skipped, the first word may be in any case, and a byte order mark and CRLF line endings are taken. A problem in a typed line names that line, counted from 1 with blank lines and comments included. Any carriage return but one that ends a line is refused at its line, because many editors show a line break there and the line numbers would not match.
- **A count is a number counted (Benji's "Counted-only").** A count is digits, from 1 to 1,000,000, recorded with the method `counted-by-user`. `about 80`, `~80` and `80?` are refused, with the reason: version 1 has no count method for a person's estimate. A count of 0 is refused as well: an add of none adds nothing, and a line counted to none is a `remove`.
- **A typed line is a person's word.** A line added is `confirmed_by_user`, has no evidence, no candidates and no history, and is a `bin` when its fourth field says `bin`. A `count` copies the line whole and changes its quantity and its history only: it adds `{"at": <--made-at>, "what": "Counted by hand: N."}`, and the line keeps its class and its evidence. A count is refused when the line's history has an entry later than `--made-at`, because history is written oldest first. A change's reason is the reason typed; when none is typed it is "Counted by hand: N." for a count and "No reason was typed." for a remove. An add's reason is always "Counted by hand: N.", and its note goes on the line.
- **An add where the part already is, is refused (Benji's "Same-place").** An add of a part that the inventory holds at the same place is refused, and the message gives the `count` line to write instead. An add of a part that a line above adds at the same place is refused too, and the message asks for the two to be written as one line. Such an add is most likely a recount written as an add, and taken it would double what is held. At another place an add is a line of its own. Places compare exactly as typed, and a line with no place is at the same place as another with none. The rule is the maker's: the validator still allows two lines of one part, and a proposal written by hand may still add one.
- **One proposal changes a line once, and holds at most 200 changes.** A second `count` or `remove` of one `item_id` is refused at its line (ADR-0016 rejected several changes to one line in one proposal). A file of more than 200 changes is refused whole, because a person reads every change before confirming; the message says to make a proposal of the first ones, apply it, and make the next against the inventory it leaves.
- **The same input makes the same file.** The time (`--made-at`, in UTC, to the second) and the name (`--made-by`) are given on the command line, and the clock is never read (ADR-0012). A new line's `item_id` is the part id's name after the slash, with `.` and `_` turned into `-` and cut so that the id fits in 64 characters, then `-` and the first number no line has, among the inventory's lines and the ones added above: `electronic/pinheader-2.54-1x04` makes `pinheader-2-54-1x04-1`. A line the same file removes keeps its id, so no add takes it. The proposal's id is `typed-` and the first 12 hex digits of the SHA-256 of the proposal without its id, and the file is two-space JSON in UTF-8 with one newline at the end. The same lines, inventory, time, name and `--note` make the same bytes.
- **It writes one new file, outside every store.** `--out` must not be there yet: anything at that path, a link to nothing included, is refused before the file is created, because on Windows an exclusive create follows a link to nothing; and the file is never replaced. A path inside any store is refused: inside a folder, at any depth, that holds a store's marker, `store.json` (ADR-0013), whichever store it is, and inside the folder `OBC_STORE` names, whether or not that folder is a store yet. A folder that cannot be looked at is refused as well, since it might be a store. A proposal reaches a store only through an apply (ADR-0017), which reads it from wherever it is and keeps its own copy in the store. Nothing else is opened to write. A refused run leaves no file, unless its write failed part way and the part written could not be removed; the refusal then names that file.
- **What it writes is what a preview takes.** Before the file is written, the proposal gets the preview's checks: the validator's proposal check, then the lay over the inventory. Then the inventory it would make is checked as an inventory. A problem in a change is reported at the line the change came from. A problem in the inventory after is reported as a fault in the maker, not in the lines.
- **No hash is printed.** The maker prints the proposal's id, what it holds and the command that previews it. The hash that applies a proposal comes from its preview, after a person has read what it would do (ADR-0017).
- **The inventory** is the one `--inventory` names, or else the one the other scripts find (ADR-0013). A version 0 inventory is refused, because a proposal names lines by `item_id`. The exit code is 0 when the proposal was written, 1 when it was refused, and 2 when the inventory cannot be named.

**Consequences.** A test makes a store with `init`, makes a proposal from typed lines, previews it, applies it, and makes the next against the inventory it left. Another watches every open to write: a run writes `--out` only, and a refused run writes nothing. `example/inventory-lines.txt` holds three lines against `example/inventory.v1.json`; a test makes a proposal from it and checks that the README shows what it makes, and CI makes and previews it too. A typed line cannot confirm a guessed (`inferred`) line: a count keeps the line's class, and an add at the guessed line's place is refused in favour of that count. Confirming a guess is left to the confirmation screen (ADR-0017). A file that removes a line and adds its part at the same place is refused, because the line is held while the file is read: the remove and the add go in two proposals. The example proposal's `bme280-spare`, added with no place beside `bme280-breakout`, which has none either, passes the preview as before; typed, it would be refused. `Drawer 3` and `drawer 3` are two places.

Not in this change: an estimate a person types, which needs a count method version 1 does not have; an MCP tool; a proposal made from a scan or a picture; confirming a guessed line; any change to the validator, the schemas, the preview or the apply.

**Alternatives rejected.**

- **With-estimates: taking `about 80` as an estimate.** Version 1 has no method to record it with, and recording it as `counted-by-user` would make a guess a count. A new method changes the schema and the validator, and is a decision of its own.
- **Any-place: refusing an add of any part already held.** The same part in a second drawer is a line of its own, and the refusal would push it into a count that puts both drawers in one line at one place.
- **Allow: taking every add.** A recount typed as an add would double what is held, and the preview would show it as an ordinary add.
- **Writing into the store, or applying at once.** A proposal reaches a store's inventory only through an apply, which a person runs with the SHA-256 of the file, the hash the preview prints once it has shown what the proposal would do (ADR-0017); a maker that applied would skip that reading. A file it left in a store would be taken for part of the store: an export holds every file under the store's folder (ADR-0013), and a file directly in its `applied/` folder stops every apply and undo (ADR-0017).
- **Printing the hash.** A person could confirm a proposal they had not previewed.
- **Ids from the clock or at random.** The same lines would make a different file each time, and a test could not say what it expects.

---

## ADR-0020 — The matcher reads the whole version 1 inventory: an answer says what rests on an estimate, and a gap says what is probably held

**Date:** 2026-12-18
**Status:** accepted. `advisor.evaluate`, the advisor's commands, obc_mcp's `what_can_i_build`, `gaps`, `shopping_list`, `sourcing_export` and `plan_build`, and `scripts/plan_build.py` read what `advisor.read_inventory` returns, not its `owned` alone. Nothing in a version 0 answer changes.

**Context.** ADR-0015 gave an inventory line a confidence class and a count method, and `read_inventory` returns, beside `owned`, how many owned units rest on an estimate (`estimated`) and the `inferred` lines (`probably_have`). The matcher read only `owned`: `advisor.load_inventory` returned `read_inventory(...)["owned"]` and every caller passed that alone to `advisor.evaluate`. So an answer never said that a part it allocated was in part a weighed bag or a picture's guess, and an inferred line, which is rightly not owned, was shown nowhere in a matcher answer. Section 9.2 of the studio plan has the matcher show inferred items apart, as "probably have".

**Decision.**

- **Estimate-rule = Flag (Benji's choice).** An estimated count still satisfies a requirement, exactly as before: `buildable` and `makeable` keep their meaning and their value. Each answer marks what rests on an estimate, and a project that is buildable only with estimated units is shown as buildable if the estimates hold.
- **Allocation rule = Counted-first (Benji's choice).** Counted units of a part are taken first, so units rest on an estimate only once a part's counted units run out across the project. `advisor.estimated_share(taken_before, got, owned, estimated)` is that rule: of the units `taken_before + 1` to `taken_before + got`, those past the `owned - estimated` counted ones. `taken_before` is how many units of that part earlier allocations in the same `evaluate` took, in the order the allocation already runs in: the needs in their sorted order, then the optional lines. A part and its alternate are tracked apart, each with its own counts.
- **`evaluate` gains two keyword-only arguments, `estimated` and `probably_have`, both `None` by default.** With `estimated` `None` (a version 0 inventory, or a caller that passes only `owned`) the result is what it was, with no new key; `tests/test_v0_parity.py` is unchanged. `advisor.matcher_inputs(held)` gives the two arguments from what `read_inventory` returned, and nothing for a version 0 inventory.
- **With `estimated` a dict:** every entry of every `allocated` list, in `satisfied`, `gaps` and `optional`, carries `qty_estimated`, how many of its `qty` rest on an estimate. The result carries `rests_on_estimate`, true when any entry in `satisfied` or `gaps` has `qty_estimated` above 0. An optional line takes estimated units and shows them, but never makes `rests_on_estimate` true, since it never decides `buildable`.
- **With `probably_have` a dict:** each gap carries `probably_have`, a list of `{"part_id", "qty"}` for the inferred parts that would meet it, sorted by part id and empty when none would: the part and the alternates its bill of materials allows for a part requirement, and the inferred parts with that capability for a capability requirement. An inferred part is never allocated, never subtracted from a shortfall and never makes a project buildable.
- **Filament takes nothing by count.** `filament_lines` lists the spools of a material class that are held and takes none out of the stock, so there is no unit of one to be counted or estimated. Its lines carry no `qty_estimated` and `rests_on_estimate` does not look at them. Whether a held spool is a counted one is not said in this change.
- **Every caller passes both.** The advisor's `what-can-i-build`, `gaps`, `shopping-list` and `sourcing`, obc_mcp's `_load` (which now keeps what `read_inventory` returns) and so its tools, and `plan_build.preview` and `preview_file` (as keyword arguments, `None` by default, so another caller keeps working). `advisor.load_inventory` stays for a caller that needs `owned` alone; the matcher no longer uses it.
- **Printed output.** For a version 1 inventory a line that rests on an estimate says how many of its units are an estimate, a project that rests on one says it is buildable if the estimates hold (when it is short of something else it says only that some of its units are an estimate, since "buildable" would be false), and a gap names the parts probably held as inferred, not counted. A version 0 inventory prints byte for byte what it printed. The tool descriptions in obc_mcp say what the new keys mean.
- **Shopping list and sourcing quantities do not change.** An estimate does not change what is short, and an inferred part is not subtracted from it.

**Consequences.** A test holds the worked example (ten held, six counted and four weighed; one line needing 3 and another 5 give `qty_estimated` 0 and 2), counted-first across a part and its alternate and across needs, a capability need, an optional line, a version 1 inventory with no estimate, the version 0 shape, an inferred part through an alternate and a capability, the MCP tools and the two command lines, and the shopping list being the same with and without estimates. A weighed bag of resistors still counts, and the answer says so.

Not in this change: converting a version 0 file; any MCP tool that proposes or applies; confirming an inferred line; anything that writes estimates or inferred lines; the validator and the schemas.

**Alternatives rejected.**

- **Exclude: an estimate never satisfies a requirement.** Safer, but a weighed bag of resistors stops counting, and it changes what an existing method means before anything writes estimates.
- **Split: weighed satisfies, a picture's guess does not.** It needs a rule for each count method.
- **Whole-part: any estimate flags every unit of that part.** It flags a project that the counted units alone could build.
- **Estimate-first: estimated units are taken first.** The most pessimistic reading, and it flags projects the counted units could build.
- **Allocating inferred parts as a fallback.** It would make an unconfirmed guess decide `buildable`, which ADR-0015 kept it from doing.

## ADR-0021 — A bom line that is not optional is named in requires, by its part or by a capability its part provides

**Date:** 2026-12-19
**Status:** accepted. `scripts/validate.py` refuses a version 1 manifest with such a line, and so does `scripts/plan_build.py`, which checks a manifest with the same function. This settles what ADR-0009's Consequences left for a later change; ADR-0009's text is left as it was. Version 0 is unchanged: it has no bill of materials.

**Context.** `requires` is the list of needs, and a bom line adds no need; it says how a need may be met (ADR-0009). So a line that is not optional and that `requires` leaves out is never counted, never reported short and never bought: the have-and-need answer does not know it is there. ADR-0009 said nothing reports this and that the validator should cross-check the two lists. Row A3 of OBC Master's studio plan (`docs/electronics-design-studio/PLAN.md`) carries the same gap.

**Decision.**

- **Part-or-capability (Benji's choice).** A bom line whose `optional` is false is named when a requirement in `requires` has its `part_id`, or when a requirement has a `capability` that the line's own part provides. Otherwise the manifest is refused at that line, `bom[i]`, with its ref and part, and the error says to name the line in `requires` or to mark it optional.
- **What a part provides is the registry's word.** It is the part's `attributes.capabilities` in OpenPartsCore, the same field `requirement_rules` already checks a capability against. `validate.load_provides(parts_dir)` reads it, one entry per part id; `load_registry` is now built on it and returns what it did. `check_project` takes it as a fourth argument, `provides`. A version 1 file checked without it raises `ValueError`: without it a line met through a capability would be refused for want of data, not for anything in the manifest.
- **An alternate does not name the line.** Only the line's own part counts. A requirement for an alternate is a need for the alternate, and the line's own part is then a line no need covers.
- **Quantities are not compared.** A line named in `requires` passes whatever either `qty` says. ADR-0009 already reads the count from `requires`; a check that the two agree is not part of this change.
- **Optional lines are not checked.** An optional line is reported, never a gap (ADR-0009). One that `requires` also names is a need, and nothing here objects.
- **A line whose part is not in the registry gets no second error.** Its own error already says the part is not in the registry.
- **Version 1 is amended in place**, as ADR-0010 amended it: this refuses files the schema's structure allows, and no shipped file is one of them. All eleven projects in `data/projects` pass against OpenPartsCore at 24e42ace; `scan-bench` names each of its nine bom parts in `requires`, and `env-monitor-modules` names its three required lines and leaves the optional display out. The sentence is added to `V1_RULES_BEYOND_SCHEMA`, so `schema/project.v1.schema.json` is regenerated.

**Consequences.** Tests in `tests/test_manifest_v1.py` (`BomNeedTests`) hold a required line left out of `requires` (refused), an optional line left out (accepted), an optional line named (accepted), a line met by a capability its part provides (accepted), a capability its part does not provide (refused), a requirement for the line's alternate (refused), an unknown part (one error, not two), a requirement whose `part_id` or `capability` is a list or an object (refused by the structure check, with no crash here), and a version 1 check without `provides` (`ValueError`). Each test fails when the rule it holds is removed or changed. `tests/test_validate.py` checks the shipped projects against the real registry with `provides`.

Not in this change: comparing quantities; reading alternates; a check the other way, that every part need in `requires` has a bom line; the advisor, which reads what it did.

**Alternatives rejected.**

- **Part only: `requires` must name the line's part.** A manifest that asks for "any board with GPIO" and lists the board it was built with would be refused for a need it states.
- **Part, alternate or capability.** An alternate names a stand-in, not the line; counting it would let `requires` ask for the stand-in while the line's own part goes unread.
- **A warning instead of a refusal.** The validator has no warnings; every rule beyond the schema refuses, and a warning nobody reads leaves the line unbought as before.

## ADR-0022 — A part `requires` names has a bom line, and its lines that are not optional hold the count `requires` asks for

**Date:** 2026-12-19
**Status:** accepted. `scripts/validate.py` refuses a version 1 manifest that breaks either rule, and so does `scripts/plan_build.py`, which checks a manifest with the same function. This builds the two checks ADR-0021 left out (its "Quantities are not compared" and "a check the other way"); ADR-0021's text is left as it was. Version 0 is unchanged: it has no bill of materials.

**Context.** `requires` is the list of needs, and the have-and-need answer reads the count from it, a missing `qty` counting 1 (ADR-0009; `advisor.evaluate`). The bill of materials says what the build takes. ADR-0021 made every required bom line named in `requires`, but left the counts unread: a manifest could ask for one lead while its required lines hold two, so the answer would call the project ready with one lead in hand, and the second would never be bought. Nor did anything check that a part `requires` asks for has a line at all. ADR-0021 lists both under "Not in this change"; row A3 of OBC Master's studio plan (`docs/electronics-design-studio/PLAN.md`) is the row for checks between the two lists.

**Decision.**

- **Equal (Benji's choice).** For each part that a requirement names by `part_id`, the `qty` of the bom lines with that part whose `optional` is false add up to exactly the `qty` of the requirements with that part, a requirement without `qty` counting 1, as the advisor reads it. Otherwise the manifest is refused at the first such requirement, `requires[i]`, with both counts, and the error says to make them equal and to put a spare on an optional line. Several lines of one part are summed, and so are several requirements.
- **A part `requires` names has a line.** When no bom line, optional or not, has the part, the manifest is refused at `requires[i]`: the error says the bom has no line for it. An alternate is not a line, as in ADR-0021.
- **An optional line does not count.** A spare goes on an optional line whose part `requires` does not name, and ADR-0009 makes such a line reported, never a need. The count is read from the lines that are not optional only, so a requirement met only by an optional line is refused for its count (it holds 0). ADR-0009 says a part `requires` names is a need even when its line is optional, and ADR-0021 accepted that case; this change refuses it, because a need the bill of materials calls optional is two claims that disagree: the line should not be optional.
- **Only part requirements are counted.** A requirement by `capability` names no part to find a line for, and a made part (`make`) is a printed part, not a bom line; neither is counted.
- **Only a written bill of materials is compared.** When `bom` is not a list with lines (null in a version 1 file that has none, as `webcam-stand`, or an empty array, which is refused as one already), nothing is compared.
- **A malformed entry stops the comparison.** Nothing is compared when a bom line is not an object, its part is not a known part, its `qty` is not a whole count of at least 1, or its `optional` is not true or false; nor when a requirement that names a known part has a `qty` that is not such a count, or also has `capability`, `make`, `size_mm`, `material` or `min_feature_mm`. Each of those already has its own error, so it is not reported twice. A requirement that is not an object, or names a part not in the registry, or is a capability or made-part requirement, is passed over and the rest are still compared: it holds no count of a known part, so the comparison adds nothing to its error. A mistake that leaves the entries well formed can still change a count, and is then reported twice, once by its own rule and once here: a requirement for an alternate (ADR-0021's error at the line, this change's at the requirement), a line pasted twice (a repeated ref, and a count above the need), a deleted line (the steps that name its ref, and no line), and a misspelt `qty` on a requirement (an unknown field, and a count read as 1).
- **Version 1 is amended in place**, as ADR-0021 did: this refuses files the schema's structure allows, and no shipped file is one of them. All eleven projects in `data/projects` pass against OpenPartsCore at 24e42ace. Only two version 1 projects have a bill of materials: `scan-bench` (nine parts, one line each, counts equal) and `env-monitor-modules`, whose second lead (W2, for the display) is optional, so its required lines hold the one lead `requires` asks for. The sentence is added to `V1_RULES_BEYOND_SCHEMA`, so `schema/project.v1.schema.json` is regenerated.

**Consequences.** Tests in `tests/test_manifest_v1.py` (`BomCountTests`) hold equal counts (accepted), more on the bom (refused), fewer (refused), a spare on an optional line (accepted), two lines and two requirements of one part (summed, and the report names the first requirement), a requirement without `qty` (counts 1), a part with no line (refused), a capability requirement (not counted), a manifest whose `bom` is null or an empty array (not compared), a bom line that is not an object (not compared), a malformed count on either list (one error, no crash), a bom line whose `optional` is missing, null or a string (one error), and a part requirement that also has another kind's field (no count error). Each test fails when the guard it holds is removed or changed. In `BomNeedTests`, an optional line named in `requires` is now refused by its count, and a requirement for an alternate now gets this change's error as well as ADR-0021's.

Not in this change: reading alternates (a stand-in's count); counting capability requirements; the advisor, which reads what it did.

**Alternatives rejected.**

- **Below-only: refuse only a bom that holds fewer.** A bom that holds more would pass, and the extra would never be bought, since the shopping list reads `requires`; a spare already has a place, an optional line.
- **Reverse-only: build only the check that a named part has a line.** It leaves the case that started this, two leads on the bom and one in `requires`, unreported.
- **Count optional lines too.** A spare that `requires` does not name would then be counted against the need, which ADR-0009 says it is not, and a manifest asking for one lead with a spare beside it would be refused.

## ADR-0023 — A wire end on a part whose record lists its pins names one of them; an end on a part without a pin list is counted as unchecked

**Date:** 2026-12-19
**Status:** accepted. `scripts/validate.py` refuses a version 1 manifest with a wire end that breaks the rule, and so does `scripts/plan_build.py`, which checks a manifest with the same function. Version 0 is unchanged: it has no wiring.

**Context.** A version 1 manifest's `wiring` lists wires as `{from, to, net}`, each end written `REF.PIN`. The validator checked that the ref is a bom line and not a printed part, and that a pin is on one net, but not that the pin exists: `U2.VCC` on a breakout whose pin is called `VIN` passed, and so did any name at all. OpenPartsCore now records the pins of some modules (`module.pins`, its ADR-0010): four of its 127 records list them, among them the BME280 and OLED breakouts that env-monitor-modules wires. A board record has no `module`, so a board's pins are listed nowhere; env-monitor-modules' sixteen wire ends are eight on the sensor and display and eight on its board. The studio plan says a pin's function or voltage that nobody has cited stays unknown, and a check that needs it says so and does not guess (row M4).

**Decision.**

- **Unchecked (Benji's choice).** A wire end whose bom part's record lists no pins is not refused. It is counted as unchecked, and `validate.py` prints the count of checked and unchecked wire ends after its summary line. Nothing is guessed from the part's name or kind.
- **A listed part's pin is one of its pins, exactly.** When the part's record lists its pins, the end's pin name must be one of them, compared exactly; the error lists the part's pins in the record's order. Pin names are unique without regard to case (OpenPartsCore ADR-0010), so when the name differs from one of them only in case, the error names that pin; it is still refused, since the manifest is what a builder reads.
- **What is counted.** Every wire end whose ref is a bom line is counted once, checked or unchecked; a refused end is counted as checked. An end that names no bom line, or a printed part, is refused as before and not counted. A wire's two ends are counted separately, and a pin on several wires is counted on each.
- **Pins are an input, as provides is.** `validate.load_pins(parts_dir)` gives each part id whose record lists its pins, with their names (`validate.pins_of(entry)`). `check_project` takes it as `pins`, and a version 1 manifest is not checked without it: a run that forgot to load pins would otherwise pass every end as unchecked, and read as a registry that lists none. An empty map is allowed and makes every end unchecked. `check_project` takes an optional `counts` dict that it adds the two counts to; the list it returns is still the errors alone.
- **Version 1 is amended in place**, as ADR-0021 and ADR-0022 did: this refuses files the schema's structure allows, and no shipped file is one of them. All eleven projects in `data/projects` pass against OpenPartsCore `24e42ace`, with 8 wire ends checked and 8 unchecked.

**Consequences.** Tests in `tests/test_manifest_v1.py` (`WirePinTests`) hold the fixture's counts, a pin the part does not list (refused, with its pins), a pin in another case (refused, and named), an end on a part without a pin list (counted, not refused), an empty pin map, a refused end counted as checked, ends that name no bom line or a printed part (not counted), the `ValueError` without pins, and `pins_of`. `tests/test_validate.py` checks the shipped projects' counts against the real registry, and `tests/test_plan_build.py` that the preview declines a wire to a pin the part does not list. `plan_build`'s preview does not report the counts.

Not in this change: board pin records (an OpenPartsCore schema decision: `module` is allowed only on electronic parts); voltage domains (`module.domains`) and pin functions; bus addresses.

**Alternatives rejected.**

- **Refuse an end on a part without a pin list.** env-monitor-modules would be refused for its board, whose record cannot carry pins, and so would any project wired to a board.
- **Match pin names without regard to case.** A manifest that says `vin` where the part says `VIN` would pass and be printed as written; the hint gives the right name instead.
- **Default `pins` to an empty map.** Every caller that did not pass it would pass every end unchecked, and nothing would say so but a count nobody printed.

## ADR-0024 — Where a wired pin goes on an alternate is found by a shared pin function, and reported, not refused

**Date:** 2026-12-19
**Status:** accepted. `scripts/validate.py` prints the report after its summary; nothing is refused, and the exit code is unchanged.

**Context.** A version 1 bom line may name `alternates`, parts that do the same job (ADR-0009), and the advisor counts an alternate as meeting the line's need. The `wiring` is written with the line's own part's pin names, and an alternate's record may name the same pins otherwise: env-monitor-modules wires its Adafruit BME280 at `U2.VIN`, `U2.GND`, `U2.SDI` and `U2.SCK`, and the SparkFun alternate's matching pins are `3V3`, `GND`, `SDA` and `SCL`. ADR-0023 checks a wire end against the line's own part only, so nothing said how a swapped part is wired (studio plan, row M4, rung 2).

**Decision.**

- **A shared function (Benji's choice).** OpenPartsCore gives each pin of a module record a list of `functions` (ADR-0010 there). A wired pin of the line's part maps to the alternate's pin whose functions share at least one with it, when exactly one pin does. No pin, or several, is listed with the candidates and nothing is chosen. Requiring the same list of functions was rejected below.
- **A clash only across nets (Benji's choice).** Two wired pins of the part that map to one pin of the alternate are marked as a clash when their wires are on different nets, since the swap would join them. On one net, as two ground pins are, both stay mapped.
- **Reported, never refused.** `validate.alternate_pin_map(project, functions)` gives one row per wired pin of the part, per alternate: `mapped`, `none`, `several`, `clash`, or `not compared` when either record lists no pins or the part's record does not list the pin, with `unlisted` naming that record. A pin on several wires is one row. `validate.py` runs it on each version 1 manifest it accepted and prints one line of counts. It prints each row that is not `mapped`, or every row with `--alternates`. A manifest is never refused for it: wiring a substitute is a person's job, and the report says where to look.
- **Pin functions are read as pins are.** `validate.load_pin_functions(parts_dir)` gives each part id whose record lists its pins, with each pin's functions (`validate.pin_functions_of(entry)`). It lists the same part ids as `load_pins`.

**Consequences.** All 8 wired pins of env-monitor-modules map to one pin each on their alternate: on the SparkFun BME280, `VIN` to `3V3`, `GND` to `GND`, `SDI` to `SDA` and `SCK` to `SCL`, and on the SparkFun display, `VIN`, `GND`, `Data` and `Clk` to `3V3`, `GND`, `SDA` and `SCL`. None clash and none is left unmapped. `tests/test_alternate_pins.py` holds each outcome, both clash cases, a pin on several wires, a ref that begins another ref, the printed lines, and those 8 rows read from the records themselves.

Not in this change: a board's alternates, since a board's record lists no pins (ADR-0023); a check that the alternate's mapped pin is in the same voltage domain; the advisor or `plan_build` showing the map; an alternate's quantity.

**Alternatives rejected.**

- **The same list of functions.** It maps 6 of the 8 pins. The Adafruit display's `Data` and `Clk` are I2C and SPI pins, while the SparkFun display's `SDA` and `SCL` are I2C only, so those two are left unmapped.
- **A pin map written into the bom line.** The manifest author would write by hand what the records already say, and a written map can disagree with the records with nothing to notice.
- **Refuse a manifest with an unmapped pin.** An alternate with a pin no function matches would make a manifest wrong that is right for its own part.
- **Pick one of several candidates,** for example the pin with the most functions in common. On a module with separate I2C and SPI data pins it would pick for a bus the wiring does not name.

## ADR-0025 — A bom line's part is swapped for one of its alternates by a command that prints the swapped manifest and writes nothing

**Date:** 2026-12-19
**Status:** accepted. `scripts/swap_part.py` is new; nothing else changes what it reads or writes.

**Context.** ADR-0024 reports where each wired pin of a bom line goes on each of its alternates, and nothing acted on it: a person who buys the alternate has a manifest that names the other part, its pins and its count. env-monitor-modules lists the SparkFun BME280 as an alternate of its Adafruit one, and its wiring names the Adafruit's `VIN`, `GND`, `SDI` and `SCK`.

**Decision.**

- **One command, printing, writing nothing.** `python scripts/swap_part.py <project-id> REF ALTERNATE` (or `--manifest FILE REF ALTERNATE`) prints the swapped manifest as JSON on stdout and exits 0. It writes no file: to keep the result, redirect it. `swap_part.swap(project, ref, alternate, functions)` is the swap on a manifest already read, and returns a new one; the one it was given is not changed.
- **The old part goes into the line's alternates (Benji's choice),** at the place the alternate held, so swapping back with the same command gives the manifest it started from.
- **The line's distributor hints are dropped (Benji's choice).** They said where the old part was seen for sale, and the alternate has none recorded. `distributor_hints` becomes `null`; `qty`, `role` and `optional` are kept.
- **Each wire end on the line moves to its mapped pin,** by `validate.alternate_pin_map` (ADR-0024). An end `REF.PIN`, on either side of a wire, becomes `REF.<the alternate's pin>`. An end on another ref is left alone, `U20` included when the ref is `U2`.
- **The swap is refused when any wired pin does not map (Benji's choice):** a pin with no candidate, several, a clash, or `not compared`. Every such pin is listed, with the candidates of a pin that has several, and nothing is printed. It is also refused, with every reason listed, when the manifest is not version 1, does not pass the validator, has no line with that ref, the line lists no alternates, or the part is not one of them.
- **The count moves with the part (ADR-0022).** When the line is not optional, its `qty` is taken from `requires` entries naming the old part, in order, a missing `qty` counting 1. An entry taken in full is removed, except that the first one is renamed to the alternate, keeping its other fields, when `requires` has no entry for the alternate; one taken in part keeps the rest of its count. When `requires` already names the alternate, that entry's `qty` grows by the line's. When it does not, the entry made for the alternate also counts the alternate's other lines that are not optional, which until then could be named only by a capability. A line that is optional leaves `requires` as it is, and so does a requirement by capability.
- **The result is checked as the input was.** `validate.check_project` gains a keyword-only `text`, checked in place of the file's contents under the file's name; `swap_part` checks the manifest before the swap and the printed text after it, and refuses either one the validator does not accept. The output is `json.dumps` with an indent of 2, ASCII only.

**Consequences.** `python scripts/swap_part.py env-monitor-modules U2 electronic/sparkfun-15440-bme280-qwiic` prints a manifest whose U2 is the SparkFun BME280, with the Adafruit one as its alternate and no hints, whose wires end at `U2.3V3`, `U2.GND`, `U2.SDA` and `U2.SCL`, and whose `requires` asks for one SparkFun BME280 in the Adafruit's place. Saved as `env-monitor-modules.json`, since a manifest's id is its file name, it passes the validator, and swapping it back gives the shipped manifest with U2's hints `null`. `tests/test_swap_part.py` holds each rule, each refusal and the command's exit codes (0 printed, 1 refused, 2 a usage error: an unknown project id or a file that cannot be read).

`plan_build --manifest` declines the printed file as it declines any manifest from outside the catalogue with no `policy_categories` (ADR-0014): the swap writes no declaration for it. Previewing a swapped catalogue project is the next change (Benji's choice).

Not in this change: steps and other free text that name the part, which are not rewritten (the shipped steps name refs, not parts); a quantity ratio between a part and its alternate; `provenance.derived_from`; a board's alternates, since a board's record lists no pins (ADR-0023); `plan_build` or the MCP server offering the swap.

**Alternatives rejected.**

- **Drop the old part.** Swapping back would need the person to know which part it was.
- **Keep the hints.** They would name a seller and a date for a part the line no longer names.
- **Write the file in place.** A catalogue manifest is reviewed by pull request, and a command that rewrites it would bypass that; a printed file can be read before it is kept.
- **Leave unmapped ends as they are,** with a warning. The manifest would name pins the alternate does not have, which the validator refuses (ADR-0023), so the result would be printed and then fail.

## ADR-0026 — plan-build previews a catalogue project with one part swapped, as the catalogue's, and says so

**Date:** 2026-12-19
**Status:** accepted. `scripts/plan_build.py` gains `--swap` and `preview_swapped()`. This amends ADR-0014 item 5: a preview is also declined when the swap asked for is refused (`swap-refused`), and a preview or decline that asked for a swap carries a `swap` block.

**Context.** ADR-0025 prints a swapped manifest and writes nothing, and `plan_build --manifest` declines that file, since it declares no `policy_categories` and a file from outside the catalogue is not believed when it says `trust: catalogue` (ADR-0014 item 6). So a person who could buy the alternate had no preview of the build with it. `swap_part.swap` changes only the line's part, its alternates and hints, the wire ends on the line and, for a line that is not optional, the counts in `requires`: what the project declares, its steps, hazards, tools and skills are the shipped ones.

**Decision.**

- **One swap, by id.** `python scripts/plan_build.py <project-id> --swap REF=ALTERNATE --as-of ... --max-age-days ...` previews the catalogue project with bom line REF's part swapped for ALTERNATE, as `swap_part.swap_text` swaps it. Nothing is written: the swapped text is passed to the validator and the preview as text, under the catalogue file's name (`preview_file` gains a keyword-only `text`, as `check_project` did in ADR-0025). `--swap` with `--manifest` is a usage error (exit 2): a file from elsewhere is swapped with `swap_part.py` and previewed as any file from elsewhere is, which is declined until it declares `policy_categories`. So is a `--swap` that is not `REF=ALTERNATE`.
- **The swapped manifest is still the catalogue's (Benji's choice),** so it declares `none` as the shipped one does (ADR-0014 item 6), and `from_catalogue` is set only for a file `catalogue_manifest` found. The preview says what that rests on: a `swap` block with `ref`, `from` (the line's part before the swap), `to` and `basis`, which says the alternate is one the catalogue lists but the build with it has not been reviewed, and that the declaration, steps, hazards, tools and skills shown are the ones written for the project as shipped. The text view prints it under the title.
- **A refused swap is a declined preview, exit 1 (Benji's choice),** with code `swap-refused` and swap_part's reasons as its `errors`, as `manifest-invalid` carries the validator's. Nothing of the build is read, so the refusal block is the one `manifest-invalid` gives, and a list that cannot be read is reported as well. The `swap` block is there with `from` and `basis` null.
- **What the preview shows changes only where the swap does.** The advisor counts a line's alternates as meeting its need (ADR-0024's context), and the swap keeps the line's part and alternates as one set, so, when no other line names either part, a held part of that set meets the need before and after. The requirement is named by the alternate, and its to-buy line has no source recorded, since ADR-0025 drops the line's distributor hints.

**Consequences.** `python scripts/plan_build.py env-monitor-modules --swap U2=electronic/sparkfun-15440-bme280-qwiic --as-of 2026-12-19 --max-age-days 90 --json`, against the shipped example inventory, gives a preview declared `none` by the catalogue whose only differences from the unswapped one are the `swap` block, `have_and_need`, where the BME280 requirement is the SparkFun one, and `to_buy`, where that line has no source recorded (2 of 4 lines with a source, where the unswapped preview has 3). `--swap U1=...` on the same project is declined: U1, a board, lists no alternates. The MCP tool `plan_build` does not take a swap; that is a later change (Benji's choice). `swap_part` imports `plan_build`, so `plan_build` imports `swap_part` inside `preview_swapped`.

**Alternatives rejected.**

- **Decline the swapped project as undeclared.** The swap changes no field a declaration covers, and the person would have to write a declaration for a project the catalogue already declared.
- **Keep the declaration and say nothing.** The preview would read as a reviewed build when the build with the alternate has not been reviewed.
- **Exit 2 for a refused swap.** Exit 2 is a request that could not be read; a refused swap is an answer about the project, with reasons, as a decline is.

## ADR-0027 — the MCP tool `plan_build` takes a swap, spelled as `--swap` is

**Date:** 2026-12-19
**Status:** accepted. `obc_mcp/server.py`'s `plan_build` gains an optional `swap`, and `scripts/plan_build.py` gains `parse_swap()`, which `--swap` and the tool both use. This settles what ADR-0026's Consequences left for a later change; ADR-0026's text is left as it was.

**Context.** ADR-0026 gave the script `--swap REF=ALTERNATE`, and the MCP tool, which an assistant calls, took no swap (Benji's choice, as a slice of its own). The tool's answer is the script's `--json` answer plus `data_source` on a preview (ADR-0014), so the swap's answer, its `swap` block and its `swap-refused` decline were already decided.

**Decision.**

- **One string, spelled as `--swap` is (Benji's choice).** `plan_build(project_id, as_of, max_age_days, swap="")`. An empty `swap` is no swap, and so is a null one from a client, and the answer is the one the tool gave before. This differs from the script, where `--swap ""` is a swap that cannot be read and exits 2: the tool's argument is always there, and empty is how a client leaves it out. `swap="U2=electronic/..."` gives what `scripts/plan_build.py <project-id> --swap U2=electronic/... --json` prints, plus `data_source` on a preview. The parse is `parse_swap()`, one function for both, so the two cannot come to read a swap differently.
- **A swap that is not REF=ALTERNATE is an error, not a decline (Benji's choice),** as it is exit 2 from the script: no '=', an empty side or a second '='. It raises `ValueError` (since passed on as a `ToolError`, so that the text still reaches the caller) once the project id is found in the catalogue (an unknown id is refused first) and before the inventory, the parts or the manifest is read, with what was typed quoted as the validator quotes a value. A swap the project does not allow is the declined answer ADR-0026 gives (`swap-refused`, exit 1 from the script).
- **The swap is checked against the parts the preview is judged against.** The tool passes `preview_swapped` the folder `OPC_DIR` names, the one its registry is loaded from.
- **Still ten tools.** The swap is an argument of `plan_build`, not a tool of its own, and no argument names a file or a list.

**Consequences.** `plan_build("env-monitor-modules", "2026-12-19", 90, swap="U2=electronic/sparkfun-15440-bme280-qwiic")`, against the shipped example inventory, equals the script's `preview_swapped` answer for the same inputs once `data_source` is removed, and `swap="U1=..."` equals its decline, which carries no `data_source`. The tests that pin the tool's parameters now name four, three of them required. The CLI's message for a malformed `--swap` now begins `--swap: a swap is REF=ALTERNATE`; it still exits 2.

**Alternatives rejected.**

- **Two arguments, `swap_ref` and `swap_to`.** No parsing, but a spelling the script does not use, so a swap read in one place would have to be rewritten for the other.
- **A declined answer for a malformed swap.** A swap that cannot be read is a request the tool could not take, as an unknown project id is; a decline is an answer about the project.

## ADR-0028 — the build preview shows the wiring, and a swapped one shows where each pin went

**Date:** 2026-12-19
**Status:** accepted. `scripts/plan_build.py` gains `wiring_of()`, the preview gains a `wiring` block, and a swapped preview's `swap` block gains `pins`. This does one of the things ADR-0024 left out ("the advisor or `plan_build` showing the map"); the advisor still does not show it. ADR-0024's and ADR-0026's text is left as it was.

**Context.** A version 1 manifest records how its parts are wired (ADR-0014), the validator holds each wire end to a pin its part's record lists and counts the ends it could not hold (ADR-0023), and a swap moves each end on the swapped line to the alternate's pin (ADR-0024, ADR-0025). The preview showed none of it, so whoever reads a preview before a build was not told what to connect to what, which ends no record backs, or, after a swap, that `SDI` is now `SDA`.

**Decision.**

- **Every preview carries the wiring (Benji's choice),** swapped or not, as data and in the text view: each wire's net and both ends, each end with its ref, pin, the part its ref names in the bom, and `checked`.
- **An end is `checked` when its part's record lists pins** (`validate.pins_of` is not None), which is when the validator has held it to one of them; otherwise it is unchecked, as ADR-0023 counts it. `counts` gives `checked` and `unchecked`, and they are the counts `validate.check_project` keeps for the same manifest and records. The text view names each part with no pin list once, with its ref.
- **A version 0 manifest's block is `not_recorded`**, as print time is: that version has no wiring field. A version 1 manifest whose `wiring` is null gives `none_named`, as its tools and skills do. Neither is an empty list, which would read as a build with nothing to connect.
- **A swapped preview's `swap` block lists each wired pin of the line's part with the alternate's pin it moved to and its net** (`pins`), the rows of `validate.alternate_pin_map` for that line and alternate. A swap that is accepted has every wired pin mapped (ADR-0025 refuses the rest), so each row is one pin to one pin. The wiring block of a swapped preview is the swapped manifest's, so its ends already name the new pins; `pins` says which they were. A refused swap's `pins` is null, as its `from` and `basis` are. The text view prints the pins under the swap's basis, or "none wired" for a line none of whose pins is wired.
- **The MCP tool `plan_build` returns the same,** since its answer is the script's `--json` answer plus `data_source`. Still ten tools.

**Consequences.** The shipped `env-monitor-modules` previews 8 wires, 8 ends checked and 8 unchecked, all on U1, a board, whose record lists no pins (OpenPartsCore ADR-0010). Swapped to the SparkFun BME280 it lists VIN to 3V3, GND to GND, SDI to SDA and SCK to SCL. A swapped preview now differs from the shipped one in `wiring` as well as in `have_and_need` and `to_buy`. A declined preview carries no wiring, as it carries nothing of the build.

**Alternatives rejected.**

- **Wiring on a swapped preview only.** The ends no record backs matter as much before a swap as after it, and a block that is sometimes absent is one more case for a caller to tell apart.
- **Each moved end's old pin on the wiring block itself.** It repeats `pins` once per wire, and a wire end would carry a name that is not in the manifest it came from.
- **An empty list for a manifest with no wiring.** It says the build connects nothing, which neither a version 0 manifest nor a null field records.

## ADR-0029 — a swapped preview names the steps to re-read

**Date:** 2026-12-19
**Status:** accepted. A swapped preview's `swap` block gains `steps`. Steps are still not rewritten, as ADR-0025 left them; ADR-0025's and ADR-0026's text is left as it was.

**Context.** A swap rewrites a bom line's part, the requirement that names it and the wire ends on it (ADR-0025), but not the steps: a step names refs, not parts, so it stays valid, and its text is free text written for the part the project shipped with. The `env-monitor-modules` steps say where the lead goes on "the sensor breakout" and which of its sockets is free; that is true of the Adafruit board and has not been checked against the SparkFun one. A swapped preview said only, in its basis, that the steps are the ones written for the project as shipped (ADR-0026), not which of them name the swapped line.

**Decision.**

- **The `swap` block lists the steps whose `parts` name the swapped ref** (`steps`, their numbers in order): their text was written for the old part, so they are the ones to re-read. Nothing is rewritten and nothing is judged; a step is listed because its `parts` name the ref, not because of what its text says.
- **In the swap block only (Benji's choice).** `scripts/swap_part.py` writes the manifest and says what it changed, as before; it does not list steps.
- **A manifest with no steps, or none naming the ref, gives an empty list,** printed as "none": there is no step to re-read. A refused swap's `steps` is null, as its `from`, `basis` and `pins` are.
- **The text view prints the list under the pins,** naming the part the steps were written for. The preview shows only the steps that carry a hazard, so the numbers are those of the manifest's steps.
- **The MCP tool `plan_build` returns the same,** since its answer is the script's `--json` answer plus `data_source`. Still ten tools.

**Consequences.** Swapping U2 of the shipped `env-monitor-modules` for the SparkFun BME280 lists steps 1, 3 and 4; swapping U3 for the SparkFun OLED lists step 4. None of those steps carries a hazard, so the preview does not show their text. A step whose text speaks of the part but whose `parts` do not name its ref is not listed.

**Alternatives rejected.**

- **Rewriting the step text for the alternate.** Nothing in a part record says what a step should say about it, and a rewritten step would read as reviewed when it has not been.
- **Listing the steps in `swap_part.py`'s output as well.** Benji chose the preview only; the swap's own output says what it changed in the file, and the steps are not changed.
- **Matching the ref or the part's name in the step text.** Free text names a part in words ("the sensor breakout"), not by ref, so a match would miss steps and catch others by chance; `parts` is the field the validator holds to the bom's refs.

## ADR-0030 — the build preview draws the wiring as Mermaid text

**Date:** 2026-12-20
**Status:** accepted. The preview's `wiring` block gains `diagram` when its status is `recorded`. ADR-0028's text is left as it was.

**Context.** The preview lists each wire's net and both ends (ADR-0028), and a swapped preview's list is the swapped manifest's. The studio plan's row M4 asks for a wiring diagram that follows a part change without hand edits. A list of wires is a net list, not a diagram: who reads it has to draw the picture.

**Decision.**

- **The block carries `diagram`, Mermaid flowchart text (Benji's choice),** built from the same wires by `diagram_of()`: one box per ref, labelled with the ref and the part its line names, in the order the wires first name them; one line per wire, labelled with its net and both pins. It is text, so the assistant can pass it on and a Markdown viewer that renders Mermaid can draw it, and two previews' diagrams can be compared line by line.
- **A wire is drawn solid only when both its ends are `checked`,** and dotted otherwise. The picture claims no more than `counts` does: an end on a part whose record lists no pins is drawn as unbacked.
- **Each box's id is the ref behind the prefix `ref_`, and every label is quoted,** so a ref such as `end` or `graph` is not read as a Mermaid keyword. The manifest's patterns for refs, pins, nets and part ids allow no quote or bar, so no label needs escaping; a manifest that does not match them is declined before it is previewed.
- **A swapped preview's diagram is drawn from the swapped manifest's wiring,** as the rest of the block is: the box for the swapped ref names the alternate, and its lines name the alternate's pins.
- **The text view prints the diagram after the wires,** under "diagram (Mermaid):". A `none_named` or `not_recorded` block has no diagram: there are no wires to draw.
- **The MCP tool `plan_build` returns the same,** since its answer is the script's `--json` answer plus `data_source`. Still ten tools.

**Consequences.** The shipped `env-monitor-modules` draws three boxes and eight dotted lines: every wire has one end on U1, a board, whose record lists no pins (OpenPartsCore ADR-0010). Swapped to the SparkFun BME280, U2's box names it and its lines read `SDA1: SDA1 to SDA`. The Mermaid text has not been put through a Mermaid renderer in this repository; its tests check the text, not a drawing.

**Alternatives rejected.**

- **An SVG file.** A drawing needs a layout of its own, and writing a file would end the preview's promise that it writes nothing.
- **The diagram only behind a flag.** A caller would have to ask for the one part of the wiring meant to be read at a glance, and the block would have one more shape to tell apart.
- **A dotted line only for the unchecked end.** Mermaid draws a line, not two half-lines; marking the whole wire is the honest reading of an end nobody has checked.

## ADR-0031 — a swapped preview says whether a case follows the swap

**Date:** 2026-12-20
**Status:** accepted. A swapped preview's `swap` block gains `printed_parts`. Nothing about printed parts is rewritten by a swap, as ADR-0025 left them; ADR-0025's, ADR-0026's and ADR-0029's text is left as it was.

**Context.** Rung 2 of the studio plan's row M4 asks that the case follow a swap. A swap rewrites a bom line's part, the requirement that names it and the wire ends on it (ADR-0025), never a printed part. `env-monitor-modules`, the only catalogue project with alternates, names no printed part (`printed_parts` is null), so there is no case to follow. A swapped preview said nothing about the case: its printing block says only that the manifest names no part to print or make, the same as the unswapped preview, and a reader of the swap block could not tell whether a case had been left behind.

**Decision.**

- **The `swap` block lists the refs of the manifest's printed parts** (`printed_parts`, in the manifest's order). A swap changes none of them, so they are the shipped ones; nothing is judged about whether one still fits the alternate.
- **An empty list says the project names none,** printed as "printed parts: none named, so no case follows the swap". A non-empty list is printed as "printed parts, not changed by the swap:" and the refs. A refused swap's `printed_parts` is null, as its `from`, `basis`, `pins` and `steps` are.
- **In the swap block only (Benji's choice).** The unswapped preview's printing block already says the manifest names no part to print or make; it is unchanged. `scripts/swap_part.py` is unchanged too, and a test holds that it leaves `printed_parts` as it found them.
- **The text view prints the line under the steps.** The MCP tool `plan_build` returns the same, since its answer is the script's `--json` answer plus `data_source`. Still ten tools.

**Consequences.** Swapping U2 or U3 of the shipped `env-monitor-modules` gives an empty list and the line that no case follows the swap. No catalogue project with alternates names a printed part, so the non-empty line is reached only by the tests' own manifest. Rung 2's case stays blocked: the project's board, `boards/adafruit-qtpy-esp32s3`, has no `envelope_mm` in OpenPartsCore, so no enclosure is generated for it.

**Alternatives rejected.**

- **Saying it in the unswapped preview as well.** Its printing block already says the manifest names nothing to print or make; the case matters to a reader of the swap, which is where the line is.
- **Naming the printed parts that might not fit the alternate.** A printed part names no bom ref it fits, so there is nothing to match on; listing them all, unchanged, is what is known.
- **Rewriting a printed part for the alternate.** Nothing in a part record says how a case should change for it, and a rewritten part would read as checked when it has not been.

## ADR-0032 — a swapped pin's voltage range is reported, and flagged where the alternate's is narrower

**Date:** 2026-12-20
**Status:** accepted. Each row of a swapped preview's `swap` pins gains `from_v`, `to_v` and `voltage`, and `scripts/swap_part.py` notes a narrower pin on stderr. Nothing is refused. This is the voltage-domain check ADR-0024 left out; ADR-0024's text is left as it was. `scripts/validate.py`'s own report on alternates is unchanged.

**Context.** A swap moves each wired pin of a bom line's part to the alternate's pin that shares a function with it (ADR-0024, ADR-0025), and nothing looked at voltage. OpenPartsCore's module records give each pin a voltage domain, one of the record's `module.domains`, each a named range `min_v` to `max_v`; ground and no_connect pins carry none. In `env-monitor-modules` the Adafruit BME280's `VIN`, `SDI` and `SCK` are in its domain `vin`, 3.0 to 5.0 V, and the SparkFun alternate's `3V3`, `SDA` and `SCL` in its domain `v3v3`, 1.8 to 3.6 V. What the build feeds a pin is not known: it comes from the board, and a board's record lists no pins (OpenPartsCore ADR-0010).

**Decision.**

- **Each mapped pin carries both ranges and a verdict.** `validate.swap_voltage(row, domains)` gives `from_v`, the range of the part's pin, and `to_v`, that of the alternate's pin it maps to, each `[min_v, max_v]` from the record, or null when the record gives the pin no domain. `validate.load_pin_domains(parts_dir)` reads them (`validate.pin_domains_of(entry)`) and lists the same part ids as `load_pin_functions`.
- **Narrower is "does not hold all of it" (Benji's choice).** The verdict is `narrower` when `to_v` does not hold all of `from_v`, so a range shifted to one side counts too: whatever fed the old pin may be outside the new pin's range. It is `same or wider` when it holds it, and `not stated` when either range is null.
- **A flag, never a refusal (Benji's choice).** The text says, for a narrower pin, to check that the supply fits the new range. The supply is not known here, so a narrower pin is a prompt to check, not a fault, and a swap or a preview is never refused for it.
- **Where it shows.** The preview's text view prints one line per moved pin under the pins line, under the heading "voltage, by each pin's domain in its record". The MCP tool `plan_build` returns the same rows, since its answer is the script's `--json` answer plus `data_source`; still ten tools. `scripts/swap_part.py` prints one `note:` line on stderr for each narrower pin and changes nothing it prints on stdout, nor its exit code.

**Consequences.** Swapping U2 of `env-monitor-modules` flags `VIN -> 3V3`, `SDI -> SDA` and `SCK -> SCL` as narrower, 3 to 5 V to 1.8 to 3.6 V, and says no voltage is stated for `GND -> GND`. Swapping U3 flags `VIN`, `Data` and `Clk`, 3 to 5 V to 3.3 V. `tests/test_alternate_pins.py` holds each verdict, a shifted range, the text, and those rows read from the records themselves; `tests/test_plan_build_swap.py` the swap block and its text; `tests/test_swap_part.py` the notes and that the printed manifest does not change with them.

Not in this change: the voltage the board feeds a pin, which waits for a board record with pins; `scripts/validate.py`'s report on alternates; a check of a wire's two ends against each other.

**Alternatives rejected.**

- **Refuse a narrower swap.** The supply may well fit the new range; refusing would block a swap on a fact nobody holds.
- **Compare the domains' names.** Each record names its own domains (`vin` on one, `v3v3` on the other), so equal names say nothing about the ranges.
- **Flag the power pins only.** The records put signal pins in a domain too (`SDI` and `SCK` in `vin`), and their level follows it.

## ADR-0033 — "what should I build?" is a ranking of the evaluated projects

**Date:** 2026-12-20
**Status:** accepted. `advisor.rank` orders `evaluate`'s results; the advisor's new command `what-should-i-build` prints the ranking, and obc_mcp's `what_can_i_build` returns it as `ranking` beside `results`. Still ten tools. `what-can-i-build`'s own output, text and `--json`, is unchanged.

**Context.** The advisor answers "what can I build?" project by project, ready ones first, and says nothing about which of the rest is nearest. ROADMAP's line asked for an order "by how much of the inventory they use, or by fewest missing parts". The shipped data shows why the details matter: `scan-bench` is short 9 lines but 40 units, 31 of them extrusions and bolts; `soil-moisture-nodes` is short 3 lines and 7 units; `webcam-stand` holds every part and lacks only a spool of its filament.

**Decision.**

- **Fewest missing first (Benji's choice).** Projects are sorted by status group, then fewest lines missing, then fewest units short, then most inventory lines used, then project id. The id makes the order total, so the same inputs always give the same ranking.
- **Lines before units (Benji's choice).** `lines_missing` counts the gaps and the filament classes with no spool: each is one thing to go and get. `units_short` adds up the gaps' units and breaks ties. Seventeen lengths of extrusion are one order, and counting them as seventeen would put a project with one hard part to find below a project with a long list of bolts. A filament class has no unit count, so it adds to `lines_missing` and nothing to `units_short`.
- **A missing machine ranks below every other (Benji's choice).** The groups, in order: `BUILDABLE`; `PARTS OK, MACHINES UNKNOWN` (unknown is not a failure, ADR-0006); `MISSING PARTS`; then `NO MACHINE` and `BLOCKED` together, since buying a part fixes a shortfall and no purchase fixes a made part no declared machine can make. The first two groups are what the advisor's count of ready projects already holds; the ranking also puts a shortfall above a missing machine, which that count does not separate.
- **The values travel with the order.** Each entry is `rank`, `project`, `name`, `status`, `lines_missing`, `units_short` and `inventory_lines_used`, so a reader can check any two neighbours by hand. `inventory_lines_used` is the number of distinct owned parts the needs take; optional lines never decide a build (ADR-0009), so they are not counted.
- **A new command, a new key.** `what-can-i-build --json` prints a bare list that callers parse, so the ranking is a command of its own, `what-should-i-build`, with `--json` for its entries. The MCP answer is already an object (`data_source`, `results`), so `ranking` is added beside them and no tool is added.

**Consequences.** On the shipped example inventory and machines the ranking is env-monitor, camera-trap, macro-keypad (all ready; env-monitor uses 5 inventory lines, the other two 2), then webcam-stand (1 line missing, its filament, 0 units), lora-relay (1 line, 1 unit), two-node-mesh (1 line, 2 units), desk-air-quality, bird-feeder-cam and env-monitor-modules (3 lines and 3 units each, using 3, 2 and 0 inventory lines), soil-moisture-nodes (3 lines, 7 units) and scan-bench (9 lines, 40 units). `tests/test_ranking.py` holds each key, each group's place, the tie-breaks, that order on the shipped data, the command and the MCP key.

Not in this change: an estimate (ADR-0020) does not move a project, and an entry does not say whether one rests on an estimate; `results` still carries `rests_on_estimate`. Optional lines, a part's price and the time a build takes do not rank.

**Alternatives rejected.**

- **Most inventory used first.** It puts big projects on top even when they are far from finished; it is kept as the last tie-break.
- **Units before lines.** Bulk hardware decides the order: `scan-bench`'s bolts outweigh any project with one part to find.
- **A missing machine beside the buildable.** It reads "buildable first" literally, but the project cannot be finished by buying anything, so it is not nearer than a project one part short.
- **Reorder `what-can-i-build --json`, or add keys to each result.** The first changes an answer callers parse; the second repeats values already in each result.

## ADR-0034 — the build preview reports each I2C bus's addresses, and flags a pair that can clash

**Date:** 2026-12-20
**Status:** accepted. `plan_build.i2c_of` builds the preview's new `i2c` block, beside `wiring`, so `scripts/plan_build.py`, the MCP tool `plan_build` and a swapped preview all carry it. Nothing is refused.

**Context.** Every module record in OpenPartsCore now states the I2C addresses it can answer on (`module.i2c.addresses_7bit`) and the one it answers on with nothing strapped (`default_7bit`): 0x76 and 0x77 for both BME280 boards, default 0x77; 0x3C and 0x3D for both OLEDs, default 0x3D. No script read them, so two modules wired to one bus at the same address would preview as a working build, and the bench's bus scan had no address to expect but one written by hand. ADR-0023 left bus addresses out.

**Decision.**

- **A block in the preview (Benji's choice).** The report is part of every preview, not a validator line or a new command, so whoever previews a build sees it, and a swapped preview, which previews the swapped manifest, gets the swapped part's addresses without code of its own. A version 0 manifest's block is `not_recorded` and a null `wiring` gives `none_named`, as for `wiring` (ADR-0028).
- **A bus is a net with an I2C data pin on it.** The modules on a bus are the refs whose wired pin on that net has the function `i2c_sda` in its record, in the order the wires first name them. A board's record lists no pins (OpenPartsCore ADR-0010), so the board is never on the list; what is judged is the modules sharing it. Each module carries `addresses`, sorted, and `default`; either is null when the record states none. OpenPartsCore's validator holds a record's default to one of its addresses. `unread` names each other ref wired to the bus's net whose part has no record or lists no pins, such as the board: whether it answers on the bus is not known, so the block does not claim it does not.
- **Two levels of flag (Benji's choice).** For each pair of modules on a bus: `clash` when both defaults are stated and the same, so the two collide as shipped; `could clash` when they are not the same, or one is not stated, but the two address sets share an address, so strapping one could make them collide. Each flag names the pair and the addresses. A pair whose sets share nothing is not flagged.
- **A flag refuses nothing.** Which address a module is strapped to is in no record and no manifest, so a clash at the defaults may already be strapped apart, and a pair that could clash may never be strapped together. The block says what the records allow; the person building checks the straps.
- **The default is what a scan should find.** With nothing strapped, each module answers on its default, so the text view says so and prints addresses in hex, as a bus scan prints them. (Since withdrawn for a module with an address pin on a wire, ADR-0038.)

**Consequences.** `env-monitor-modules` has one bus, `SDA1`: U2, the BME280, at 0x77 (can be 0x76, 0x77), and U3, the OLED, at 0x3D (can be 0x3C, 0x3D), with no flag; U1, the board, is `unread`. Swapping either for its SparkFun alternate reads it on the alternate's pin, `SDA`, with the same addresses. The other shipped projects have a null wiring or a version 0 manifest. `tests/test_i2c_addresses.py` holds each level, a default or an address set not stated, a part with no pin list or no record, a module on either end of a wire or on one bus by two pins, two buses, three modules, the text and the shipped data, swapped and not; `test_plan_build_swap.py` now expects `i2c` among the blocks a swap changes.

Not in this change: `scripts/validate.py` and `scripts/swap_part.py` do not report addresses. The clock pin is not checked (since checked, ADR-0036): a module whose data pin is on a bus is on it, wherever its `i2c_scl` pin goes. A pin with more than one function is read by its functions, not by how it is used, so a pin that is both `i2c_sda` and `spi_mosi`, wired as SPI, would be listed on an I2C bus, and two such modules with one default flagged `clash`; the manifest does not say which function a wire uses.

**Alternatives rejected.**

- **A validator report.** The validator checks a manifest's shape and its references; addresses are about the build, and a report there would not reach the MCP tool or a swapped preview.
- **Refuse a clash.** A strap the records do not see can already have fixed it, so a refusal could block a build that works.
- **One level.** Flagging only equal defaults hides a pair that strapping can make collide; flagging every overlap as a clash says the shipped build fails when it does not.

## ADR-0035 — a ranking entry says whether its project rests on an estimate

**Date:** 2026-12-20
**Status:** accepted. `advisor.rank_entry` copies `rests_on_estimate` from the result it ranks, so `advisor.py what-should-i-build`, its `--json`, and the `ranking` of obc_mcp's `what_can_i_build` carry it. Nothing moves in the order. Amends what ADR-0033 left out of its entries.

**Context.** ADR-0033 ranks projects by what they hold, and with a version 1 inventory an estimated unit holds like a counted one (ADR-0020): a project held up by a weighed bin ranks beside one built from counted parts, and the ranking did not say which was which. The result under `results` already carried `rests_on_estimate`; the ranking dropped it.

**Decision.**

- **Like the results (Benji's choice).** An entry has `rests_on_estimate` exactly when its result does: with a version 1 inventory, true or false; with a version 0 inventory, no key, so a version 0 ranking is what it was (ADR-0020's rule that a version 0 answer gains no key).
- **A third line in the text (Benji's choice).** A project that rests on an estimate gets a third line under its two, in the words `what-can-i-build` prints for the same result: "buildable if the estimates hold: some of the units it uses are an estimate, not a count" where the project is buildable, "some of the units it uses are an estimate, not a count" where it is not (a part short, or a filament class with no spool). Which wording is read from the status: `MISSING PARTS` and `BLOCKED` are the two `status_of` gives a project that is not buildable, one with a gap or with a filament class no spool supplies.
- **Shown, not sorted by.** The order is ADR-0033's. An estimated unit is still a unit held, and a count can be off either way.

**Consequences.** The shipped example inventory is version 0, so the shipped ranking, text and `--json`, is unchanged; the key appears once an inventory is version 1. `tests/test_ranking.py` holds the copied key, its absence for version 0, that it moves nothing, a version 1 inventory carried from `read_inventory` through `evaluate` to the ranking, and the third line in both wordings, a project held up only by its filament, and the key and the line from the command and the MCP tool with a version 1 inventory.

Not in this change: how many units of a project are estimates, which `results` gives line by line (`qty_estimated`); and `probably_have`, which is about gaps and never makes a project buildable.

**Alternatives rejected.**

- **A boolean on every entry.** It would add a key, false, to every version 0 entry, which ADR-0020 rules out for a version 0 answer.
- **A tag on the first line.** It keeps two lines a project but cannot say "if the estimates hold" without a long first line, and the text would not match `what-can-i-build`'s.
- **Rank a project resting on an estimate lower.** ADR-0033 decided an estimate does not move a project; this change does not reopen it.

## ADR-0036 — the build preview flags an I2C clock pin wired wrong

**Date:** 2026-12-20
**Status:** accepted. `plan_build.i2c_of` gives each module on a bus a `clock` and each bus `clock_flags`, so `scripts/plan_build.py`, the MCP tool `plan_build` and a swapped preview all carry them. Nothing is refused. Amends ADR-0034's "the clock pin is not checked".

**Context.** ADR-0034 put a module on a bus by its data pin, "wherever its `i2c_scl` pin goes". Every module record in OpenPartsCore with an `i2c_sda` pin also lists one `i2c_scl` pin (SCK on the Adafruit BME280, Clk on the Adafruit OLED, SCL on both SparkFun boards), so where each clock is wired can be read from the manifest. A clock on the wrong net previewed as a working bus, and a module with its SDA and SCL swapped lands on a bus apart from the others, so no pair is flagged either.

**Decision.**

- **A clock for each module.** Each module on a bus carries `clock`: one entry for each `i2c_scl` pin of its record, in the record's order, with its `pin` and the `nets` the wires put it on, in the order the wires name them; `nets` is empty when no wire reaches it. `clock` is null when the record lists no `i2c_scl` pin, and such a module is never flagged.
- **Three faults (Benji's choice).** `split`: two or more modules on a bus have a wired clock and no net is shared by all of their clocks; the flag names those modules and every net their clocks are on. `not wired`: none of a module's clock pins is on a wire; the flag names each clock pin. `on a data net`: a module's clock pin is on a net that is a bus's data net, as when SDA and SCL are swapped on some of the modules; the flag names those pins and nets, and in `data` the modules whose data is on them. With such a swap a module wired correctly is flagged too, since the net its clock is on now carries another module's data: which side is swapped cannot be told from the records, so the line names whose data it is rather than choosing.
- **A shared net, not one net.** A record does not say which clock pin goes with which data pin, so a module with two I2C ports, on two buses, has its clocks on two nets. Judging a split by whether the clocks share a net, not by whether they are on one, keeps such a module from being flagged on each of its buses.
- **Apart from the address flags (Benji's choice).** The flags go in `clock_flags`, beside `flags`, and the text view gives one line each under the bus's address lines. `flags` and the bus line's "no clash", which are about addresses, are unchanged.
- **A flag refuses nothing,** as for the addresses (ADR-0034).

**Consequences.** `env-monitor-modules` has U2's clock, SCK, and U3's, Clk, both on `SCL1`, with no clock flag, so its text preview is unchanged; its JSON gains `clock` and `clock_flags`. A swapped preview reads the alternate's clock pin, `SCL`, also on `SCL1`. `tests/test_i2c_addresses.py` covers one net, a split, an unwired clock, a swap on one module and on every module, a record with no clock pin, a clock pin on two nets, a module with two ports, the text lines and the shipped project.

Not in this change: the board's end of a clock is not read, as for the data (OpenPartsCore ADR-0010), so a bus whose modules agree with each other but not with the board is not flagged. Net names are not judged either, so SDA and SCL swapped on every module of a bus look like a bus wired right: the modules' data share one net and their clocks another, and no clock is on a data net, unless that net is another bus's data net. A module whose clock is on the clock net of another module's second port, not of the port it shares data with, is not flagged a split. A pin with more than one function is still read by its functions (ADR-0034): a module wired as SPI has its `spi_sck` pin, which is also `i2c_scl`, read as an I2C clock. A pull-up on the clock is not checked.

**Alternatives rejected.**

- **Only a split.** It misses an unwired clock and a swap on some of the modules, which nothing else in the block shows.
- **A split whenever the clocks are on more than one net.** It flags a module with two ports on each of its buses, though each is wired right.
- **New kinds in `flags`.** One list would mix wiring faults with address ones, and "no clash" would need rewording.
- **Compare each module's clock with the board's.** The board's record lists no pins, so its clock pin is not known.

## ADR-0037 — the build preview flags a net whose pins share no voltage

**Date:** 2026-12-20
**Status:** accepted. `plan_build.voltage_of` gives the preview a `voltage` block, so `scripts/plan_build.py`, the MCP tool `plan_build` and a swapped preview all carry it. Nothing is refused. This is the check of a wire's two ends against each other that ADR-0032 left out; ADR-0032's text is left as it was.

**Context.** ADR-0032 compares a swapped pin's range with that of the pin it replaces, never with the other pins on its net. A wire joins its two ends, so every pin on a net is at one voltage. OpenPartsCore's module records give each pin a voltage domain, a range `min_v` to `max_v`; ground and no_connect pins carry none. When the ranges of the pins on a net hold no voltage in common, no one voltage on the net is in every pin's range. What the board feeds a net is not known: a board's record lists no pins (OpenPartsCore ADR-0010).

**Decision.**

- **A range for each net.** `voltage` has `status` "recorded" and `nets`: each net the wiring makes, in the order the wires first name them, with `pins`, each end on it whose record gives its pin a domain, in the order the wires first name them, with its `end`, `part_id` and `range`, `[min_v, max_v]` (`validate.pin_domains_of`); and `shared`, the highest `min_v` to the lowest `max_v`, null when those do not meet or when no pin states a range. A version 0 manifest gives `not_recorded` and a null wiring `none_named`, as for the wiring.
- **Only no shared voltage is flagged (Benji's choice).** `flag` is "no shared voltage" when the pins' ranges hold no voltage in common, and null otherwise. A shared range of one voltage, such as 3.3 V, is not flagged: the build can meet it, and ADR-0032 already flags a swapped pin whose range is narrower.
- **The stated pins are judged and the rest named (Benji's choice).** `not_stated` names each end whose record gives its pin no domain, and `unread` each ref whose part has no record or lists no pins, as the board's does. Neither is judged, so a net with one stated pin takes that pin's range and is never flagged.
- **The text shows a flag only (Benji's choice).** The text view prints one line for each flagged net, after the I2C block and before the wiring: "voltage: NET: no voltage is in every pin's range:", each stated pin's end and range, and the refs not read. A preview with no flag prints nothing for the block, so its text is unchanged; the JSON carries every net.
- **A flag refuses nothing,** as for the addresses (ADR-0034) and a swapped pin's range (ADR-0032).

**Consequences.** In `env-monitor-modules`, U2 and U3 share 3 to 5 V on each of `3V3`, `SDA1` and `SCL1`; `GND` has no range, with both modules' GND not stated; the board U1 is not read on any net. No net is flagged, so the text preview is unchanged. Swapping U2 for the SparkFun BME280 makes the shared range 3 to 3.6 V, and swapping U3 for the SparkFun OLED 3.3 V; neither is flagged. `tests/test_net_voltage.py` holds the block, the flag, a range met at one voltage, the not stated and unread pins, the text, and the shipped and swapped nets; `tests/test_plan_build_swap.py` that a swap changes the block.

Not in this change: the voltage the board feeds a net, which waits for a board record with pins; net names, such as `3V3`, are not read as voltages.

**Alternatives rejected.**

- **Print every net's range.** The shipped text preview would gain lines that say nothing is wrong.
- **Judge only nets where every end states a range.** The board's end is not read on any net of the shipped project, so nothing would be judged.
- **Flag a shared range of one voltage too.** It fires on a swap the build can meet, where ADR-0032 already flags the narrower pin.

## ADR-0038 — a wired address pin withdraws a module's default I2C address in the build preview

**Date:** 2026-12-20
**Status:** accepted. `plan_build.i2c_of` gives each module on a bus `address_pins`, so `scripts/plan_build.py`, the MCP tool `plan_build` and a swapped preview all carry them. Nothing is refused. Amends ADR-0034's "the default is what a scan should find".

**Context.** ADR-0034 took each module's default as the address a bus scan should find, since which address a module is strapped to is in no record. Three module records in OpenPartsCore give a pin the function `address_select`: SDO on the Adafruit BME280 and ADR on the SparkFun one, each also `spi_miso`, and DC on the Adafruit OLED, also `digital_in`; the SparkFun OLED's record has none. A manifest that wires such a pin may be strapping the module to another address, so the default may not be the address the module answers on. The preview still claimed it was, and called two modules with one default a `clash`, though one of them may be strapped away. Every address-select pin in the records has a second use, so a wire on one does not say that it is used to select an address.

**Decision.**

- **Address pins for each module.** Each module on a bus carries `address_pins`: one entry for each `address_select` pin of its record, in the record's order, with its `pin` and the `nets` the wires put it on, in the order the wires name them; `nets` is empty when no wire reaches it, and `address_pins` is null when the record lists no such pin. `plan_build.pins_of` builds it, and `clock` too, which `clock_of` built before.
- **Every wired one (Benji's choice).** A module with any address pin on a wire has its default withdrawn, whatever the pin's other functions. Only modules on a bus are judged, and a wrong call, such as an SDO wired for SPI, only withdraws a claim.
- **Withdraw the default (Benji's choice).** `default` keeps the record's value. The text view prints it followed by "may not hold" and gives the module a line under the bus, such as "address pin wired: U2's SDO is on ADDR", naming each wired address pin and its nets. A pair whose defaults are the same is flagged `could clash`, with the addresses the two share, not `clash`, when either has an address pin on a wire. The heading, "with nothing strapped, a scan should find each default", is unchanged. A module whose default is not stated has nothing to withdraw; its line is still given.
- **Pin and net, unjudged (Benji's choice).** A net's name is not read as a level, as for the clock (ADR-0036), and which address a level selects is in no field of a record, only in some records' notes, as prose, so an SDO on `GND` withdraws the default as an SDO on any other net does.
- **A flag refuses nothing,** as for the addresses (ADR-0034).

**Consequences.** `env-monitor-modules` wires neither U2's SDO nor U3's DC, so each carries its pin with no nets and the text preview is unchanged; a swap for the SparkFun BME280 reads its ADR, also on no wire, and one for the SparkFun OLED gives null. Every shipped and swapped text preview reads as it did before this change. `tests/test_i2c_addresses.py` covers the listing, a pin on no wire, a clash turned `could clash` from either module, each mix of functions in the records, a pin with no address function, a net named `GND`, a default not stated, the text, a module without the key, and the shipped records, swapped, not, and with U2's SDO wired to `GND`.

Not in this change: the preview does not say which address the module answers on. The level a wire holds an address pin at is not read, since the board's end of the wire is not read (OpenPartsCore ADR-0010) and net names are not judged, and which address a level selects is in no field of a record. A pin a manifest wires for another use, such as SPI, is read by its functions, as ADR-0034 reads data pins, so it withdraws the default too; a data or clock pin that a record also gave `address_select` would withdraw it whenever it is on its bus, though no record does.

**Alternatives rejected.**

- **A note only, keeping `clash`.** Two modules with one default, one of them strapped away, would still be called a collision.
- **Only pins whose sole function is `address_select`.** No record has one: SDO and ADR are also `spi_miso`, and DC is also `digital_in`, so nothing would be judged.
- **Read the level from the net's name.** Net names are not judged (ADR-0036), and which address a level selects is in no field of a record.

## ADR-0039 — with no source, a project's sketch is looked up by name

**Date:** 2026-12-22
**Status:** accepted. `env-monitor-modules` gets the catalogue's first firmware block, and `scripts/validate.py` refuses a `firmware.sketch` that is not a bare name when `firmware.source` is null.

**Context.** A version 1 manifest's `firmware` block has `source`, null or a link with its SHA-256, and `sketch`, which the checks take as a path inside the project folder. Nothing said what a null `source` means. The catalogue keeps each project as one JSON file, so a project there has no folder to hold a sketch, and the format's own test example gave the path `firmware/env_monitor_modules` with a null `source`. The sketch for `env-monitor-modules` is in Accelerapp, beside the check that reads its output (Benji's choice). Accelerapp's `firmware-build` looks `sketch` up among the sketches in its own package, capitals included, and refuses a `source` that is not null.

**Decision.**

- **A null `source` means the sketch is looked up by name (Benji's choice).** `sketch` is then the name of a sketch that Accelerapp carries.
- **A path is refused there (Benji's choice).** With a null `source`, a `sketch` with a `/` or an extension is an error. A `sketch` that another rule already refuses gets no second error.
- **With a `source`, `sketch` stays a path,** under the rules it had. Nothing builds such a manifest yet.
- **The name is checked for shape only,** as a printed model's id is (ADR-0010). A name that Accelerapp does not carry passes here, and `firmware-build` refuses it.
- **The manifest does not fix the sketch's bytes.** The commit of Accelerapp that builds it does, and the build's record lists the sketch's files with their hashes.

**Consequences.** `env-monitor-modules` names the sketch `env_monitor_modules`, the board `U1`, the core `esp32:esp32` 4.0.0, the flash method `usb-serial`, and two tests, a bus scan and a reading. `libraries` is null because the sensor's driver is inside the sketch's folder. The entry's description now says what the firmware does, that it does not use the display, and that no board has run it. With the core installed, Accelerapp at `070ef818` compiles the sketch from the entry for both of the board ids it accepts. The test example gives the bare name. A manifest with a null `source` and a path, accepted until now, is refused; no catalogue entry was one. `tests/test_manifest_v1.py` holds the rule, the one error and the entry's block.

Not in this change: a way for a project to keep sketch files of its own, which the format would need a way to say; and the build preview, which does not mention the firmware. A copy made by `scripts/swap_part.py` keeps the firmware block as it is. `U1` names no alternate, so a swap cannot put another board under this sketch.

**Alternatives rejected.**

- **Only write the rule down.** A manifest that Accelerapp refuses would pass here, and the mistake would show at its first build.
- **Give `source` the sketch's link and hash.** That fixes the bytes, but a build would have to fetch a file, and the sketch could come from another commit than the check that reads its output.
- **Keep the sketch in this repository.** What it prints and the check that reads it have to change together, and the check is in Accelerapp.

## ADR-0040 — a project's assembly steps are given in order, with the hash its build record is opened with

**Date:** 2026-12-22
**Status:** accepted. `scripts/build_steps.py` and the MCP tool `build_steps` are new. `scripts/plan_build.py` gives the previews it gave, with two faults fixed.

**Context.** A version 1 manifest holds every assembly step (ADR-0008), and nothing here gave them. The preview gives the text of a step only where the step carries a hazard (ADR-0014): one of the five steps of `env-monitor-modules`, and neither of the two of `webcam-stand`. An assistant that walks a person through a build had the parts, the wiring and the warnings, and not what to do. Two values for the build's record were missing too. Oh-Ben-Claw opens a build record with a project name that ends in a version and with the manifest's SHA-256. Nothing here gave that hash, and a manifest has no version field.

**Decision.**

- **Every step is given, in order, by a script and by an MCP tool.** A step comes with its text, its parts by name, its tools, its pictures, its check, the range when the check is a meter reading, and its hazards. The project's own tools and hazards come too, since a project can name a tool that no step names: `webcam-stand` names calipers.
- **A project the preview declines gets no steps.** The refusal list, the declaration, the manifest and a swap are checked by the preview's own functions, so what the preview declines is declined here for the same reasons. A decline gives its reasons and nothing of the build: no step, no hash and no name for a record.
- **A field left null is given as null, and named.** A version 1 manifest has every field, null where its author had nothing to say (ADR-0008), so a null does not say that nothing is needed. Each step lists in `none_named` which of its `parts`, `tools`, `pictures` and `check.against` are null. A null `reading` is not listed: it says that the check is not a meter reading. Where a whole manifest gives no steps, the answer says whether its `steps` is null or it is a version 0 manifest, which has no such field.
- **A swap is taken, and the steps it touches are marked (Benji's choice).** It is the swap the preview takes (ADR-0026). The steps then name the alternate, and each step whose `parts` name the swapped ref says which part its text was written for. The text is not changed.
- **The hash is the SHA-256 of the manifest file's own bytes,** from the one read that gives the steps. Accelerapp takes it the same way when it saves a bus scan, so the two can be compared. With a swap it is still the shipped file's, because a swap writes no file. `provenance.derived_from.sha256` is to be taken the same way: nothing had said how, and nothing here writes that field yet.
- **The record's project name is the id and the first 12 characters of that hash (Benji's choice),** such as `env-monitor-modules/c71a5e0aff71`. It changes by itself whenever the file changes, and does not read like a version number.
- **A step's name in the record is `step-` and its number (Benji's choice).** The record ties the name to one exact file, so a build picked up in a later session shows which step it stopped at.
- **It takes no date, and reads neither the inventory nor the machines.** A step does not depend on what a person owns.
- **Two faults of the preview are fixed.** A swap stopped with a traceback when a step's `parts` was null; such a step is not one to re-read. A `--manifest` file that is not there, or that cannot be opened, gave a traceback and exit code 1, which means a decline; it now gives a message and exit code 2.

**Consequences.** The MCP server has eleven tools. Oh-Ben-Claw's build record has no field for a swap, and an open one is found again by the hash alone, so a build picked up later has to be given its swap again; the tool's description says so. Any change to the file, a space included, gives another hash and another name, and a record opened before the change is not found by the new hash. A step whose text speaks of a part that its `parts` do not name is not marked, as in ADR-0029. `tests/test_build_steps.py` holds that every shipped project is answered as the preview answers it, that a decline gives nothing of the build, and that the names fit what the build record takes.

Not in this change: pictures and meter readings, which the answer passes on where a manifest has them, and no shipped manifest has any; and Oh-Ben-Claw's example configuration, which does not list this tool yet.

**Alternatives rejected.**

- **Put the steps in `plan_build`'s answer.** The preview needs a date and reads the inventory, and a step depends on neither.
- **Hash the content and not the bytes,** in the canonical JSON form the studio plan sets for records, so that a change of spacing would not count. Accelerapp's hash of the same file is of its bytes, and the two would not match.
- **Give a manifest a version field, kept by hand.** It would be right only while every edit remembered it.
- **Rewrite the steps for the alternate.** ADR-0029 rejected it: a rewritten step would read as reviewed when it has not been.
- **Give a null field without naming it.** A reader who sees no tools would take it that none is needed.

## ADR-0041 — the gaps, the shopping list and the order files follow a swap, for one project

**Date:** 2026-12-24
**Status:** accepted. The MCP tools `gaps`, `shopping_list` and `sourcing_export` take a `swap`. `plan_build.swapped_project` is new, and `scripts/sourcing.py` and `scripts/advisor.py` pass the swap on to the order text. Without a swap each of the three tools answers as it did.

**Context.** A build can be previewed with one part swapped for an alternate (ADR-0026, ADR-0027), and its steps given the same way (ADR-0040). The three tools that say what to buy took no swap. So an assistant that previewed `env-monitor-modules` with the SparkFun BME280 and then asked what to buy got the Adafruit one: in the gaps, on the shopping list, and in the order files, where it had a source and went into an upload file. Nothing in those answers said which part they were made for.

**Decision.**

- **`gaps`, `shopping_list` and `sourcing_export` take `swap`, spelled as `plan_build` takes it (ADR-0027):** `REF=ALTERNATE`. The swap is made by the function behind `swap_part.py` (ADR-0025), from the shipped manifest's text, as the preview and the steps make it, and the tool then answers for that swapped project. Nothing is written.
- **A swap is for one project, and the call has to name exactly one (Benji's choice).** A ref such as `U2` is a line of one manifest. `gaps` names one project already. `shopping_list` and `sourcing_export` can cover several, so with a swap their `project_ids` has to name exactly one. Left empty it means every project, and the call is refused and says how many that is; it is refused the same way when two or more are named. A project named twice is one project.
- **`gaps` takes it too (Benji's choice),** through the same function as the two lists, so the three answer for the same swapped project.
- **A swap that is refused refuses the call.** The refusal gives `swap_part.py`'s reasons, one to a line, under a sentence that says what could not be swapped. No answer for the project as shipped is given in its place: it would answer a question nobody asked, and a list is bought from.
- **The answer says what it was made for.** With a swap each answer carries `swap`: the `project`, the `ref`, the part swapped out as `from`, the alternate as `to`, and `basis`, the preview's sentence on what has not been reviewed (ADR-0026), word for word. The readable order text says the same in one line at its head. The CSV files keep their columns. Without a swap there is no `swap` key.
- **The alternate has no source, and the answer says so.** A swap drops the line's distributor hints (ADR-0025): they said where the shipped part was seen for sale. So `sourcing_export` lists the alternate with no source and leaves it out of the upload files, naming it under `left_out_of_distributor_files`. Nothing is looked up (ADR-0012).
- **The checks come in a fixed order:** an unknown project, then the swap's spelling, then the number of projects, then the swap itself. A misspelt swap is reported as misspelt whatever `project_ids` holds.

**Consequences.** The MCP server still has eleven tools. Of the shipped catalogue a swap can be made on `env-monitor-modules` only: its `U2` and its optional `U3` are the only bom lines that list an alternate. The eight version 0 projects have no bom, `webcam-stand` has no bom lines and `scan-bench` lists no alternates, so a swap on any of them is refused, with the reason. A part that is held still meets the line: the advisor counts a line's alternates as meeting its need (ADR-0026), and the swapped line keeps the shipped part as an alternate, so someone who holds the Adafruit BME280 is not told to buy the SparkFun one, as in the swapped preview. The three tools read no refusal list, with a swap or without, as before; the preview and the steps do. `tests/test_swapped_lists.py` holds the tests, some of them through a real client where the MCP SDK is installed, and `tests/test_server_refusals.py` has the new refusals in its table.

Not in this change: a `--swap` on `scripts/advisor.py`'s command line, whose `gaps`, `shopping-list` and `sourcing` commands answer for the projects as shipped; and Oh-Ben-Claw's studio instructions, which name `plan_build` and `build_steps` for a swap and not yet these three tools.

**Alternatives rejected.**

- **Name the project inside the swap,** such as `env-monitor-modules:U2=...`, so that a list over several projects could take one. It would be a second spelling of a swap beside the one the preview and the steps take.
- **Apply the swap to every chosen project that has the ref.** `U2` is another part in another manifest, so a swap meant for one project would be made on a second one, or be refused by it.
- **Leave `gaps` as it was.** It asks the same question of one project, and it would have gone on answering for the shipped part.
- **Answer for the project as shipped, with a warning,** when the swap cannot be made or the call names several projects. A reader who misses the warning orders the wrong part.
- **Look up a source for the alternate.** Nothing here looks anything up (ADR-0012). What would give an alternate a source is a hint that says which part it is for, a change ADR-0012 names and does not make.

**Amendment, 2026-12-29: `--swap` on `scripts/advisor.py`'s command line.** The line above that leaves it out was true of the change that wrote it. `advisor.py` now takes `--swap REF=ALTERNATE` for `gaps`, `shopping-list` and `sourcing`, and each answers for the manifest `plan_build.swapped_project` gives, as the MCP tool of the same name does. The decisions above stand. What the command line adds to them:

- **The project is the one the command names.** `gaps` names one project already. `shopping-list` and `sourcing` take a swap only when `--for` names exactly one project; left out, or naming several, it refuses the swap and the refusal says how many projects that means (Benji's choice). `--for` left out names no project, however many the catalogue has.
- **The other commands refuse a swap.** `what-can-i-build`, `what-should-i-build` and `inventory` stop and name the three commands that take one (Benji's choice). Passed over, the option would leave an answer for the projects as shipped with nothing in it that says so.
- **A refusal exits with code 2** (Benji's choice): a misspelt swap, another number of named projects than one, a swap the project does not allow, a command that takes none. No answer is printed. It is the code `plan_build.py` and `build_steps.py` give a request they cannot read. Those two answer a swap the project does not allow with a declined result and exit code 1; `advisor.py` has no declined result to print, and its exit code 1 stays what `gaps` gives when parts are missing, with a swap as without one.
- **An empty `--swap` is a misspelt one.** The MCP tools read an empty `swap` as no swap, because a call may fill every argument. On the command line the option is there only when it was typed, so `--swap ""` is refused like any other swap that is not REF=ALTERNATE.
- **The answer says what it was made for.** With `--json` each of the three carries the `swap` block the MCP answer carries. The readable text of `gaps` and `shopping-list` starts with the line the order text has among its opening lines (Benji's choice); `sourcing` prints the order text, which has it already. Without `--swap` each command prints what it printed before.
- **The checks keep their order:** an unknown project, then the swap's spelling, then the number of projects, then the swap itself.

## ADR-0042 — A wire end on a board is held to the board's pin list; where the list says it leaves pins out, an end it does not name is counted as unlisted

**Date:** 2026-12-28
**Status:** accepted. `scripts/validate.py` and `scripts/plan_build.py` read a board record's pin names. A board record has them from OpenPartsCore's schema version 3 on (its ADR-0012); against a registry where no board lists its pins, nothing changes.

**Context.** ADR-0023 holds a wire end to its part's pin list where the record has one, and counts an end as unchecked where it has none. It left board pin records out, because no board record could list its pins. OpenPartsCore's ADR-0012 changes that: a `boards` record may carry `pinout`, with `source`, `complete`, `domains` and `pins`, each pin with a `name`, its `functions` and an optional `domain`. `complete` says whether the list names every pin a project can wire to. One record has a `pinout` so far, `boards/xiao-esp32s3-plus`: 23 pins, `complete` false. ADR-0012 also says how to read it: on a list that is not complete, a reader refuses no pin name for being absent, and a domain's `nominal_v` is one figure and not a range.

**Decision.**

- **A board's pins are read for their names.** `validate.pins_of` gives a board's pin names from `pinout.pins`, in the record's order, as it gives a module's from `module.pins`. No valid record has both: `module` is allowed on electronic parts only and `pinout` on boards only. The names come back as `validate.PinNames`, a tuple that also says whether the list is `complete`. A module's list is complete. A board's is complete only where its record says `true`; anything else reads as a list that leaves pins out, the reading that refuses less.
- **A complete list is ADR-0023's rule.** An end on the board must name one of its pins exactly. The error lists the board's pins, and names one that differs only in case.
- **A list that leaves pins out refuses no name for being absent.** An end that names one of its pins is counted as checked. An end that names none of them is not refused: the pin may be one the record's author left out. It is counted as `unlisted`.
- **Such a list still refuses a name that differs from a listed one only in case (Benji's choice, 2026-12-28).** `U1.gnd` against a list that names `GND` is refused, with the names the list has and the one it differs from, and the end is counted as checked. OpenPartsCore makes the pin names of one record unique without regard to case (its ADR-0010, taken over for a board's pins by its ADR-0012), so `gnd` cannot be a pin the record's author left out. ADR-0012 says of such a list that a name it lacks is "not checked and never refused for being absent", and that a reader "may still refuse a name that differs from a listed one only in case". This rule is that refusal: a name the list lacks may be a pad nobody recorded, and a listed name in another case cannot be one. Any other name the list does not have is unlisted. `validate.refused_on_partial_list` holds the rule. Without it, a list that leaves pins out would refuse nothing, and a slip in case would go into the build steps as written.
- **Three counts.** `validate.WIRE_END_COUNTS` is `checked`, `unchecked` and `unlisted`, and every wire end whose ref is a bom line is in exactly one. `checked`: the end was held to its part's list, named there or refused. `unchecked`: the part's record lists no pins. `unlisted`: the part's list leaves pins out and does not name this one, in any case. `validate.py` prints all three after its summary line, and `check_project` adds all three to `counts`.
- **The preview says which.** Each end in `plan_build`'s wiring block carries `counted`, one of the three, beside `checked`, which stays a boolean and is true for `checked` alone. The block's `counts` has the three keys. The text names each unlisted end, with its part, on a line of its own, and adds their number to the wiring line when there is one. The diagram is unchanged (ADR-0030): a wire is solid only when both its ends are checked, so an unlisted end draws dotted.
- **A board's pins are not read for function or voltage.** `pin_functions_of` and `pin_domains_of` read `module.pins` alone, and give nothing for a board. So a board is in no alternate pin map (ADR-0024), is not a member of an I2C bus (ADR-0034, ADR-0036, ADR-0038) and is among a net's `unread` refs in the voltage check (ADR-0037), as before. The I2C and voltage answers said "no pin list" for such a part and now say "no module pin list", since a board may have a pin list. The alternate pin map's line for a pin it does not compare now says that the record "lists no module pin of that name".
- **Version 1 is amended in place**, as ADR-0023 did. This refuses only a pin name that a complete board list does not have, or one that differs only in case from a name on a board list that leaves pins out, and no shipped file has either: no shipped project names `boards/xiao-esp32s3-plus`, so the eleven projects pass with 8 wire ends checked, 8 unchecked and 0 unlisted, with or without that record's `pinout`.

**Consequences.** Tests in `tests/test_manifest_v1.py` (`BoardPadTests`) hold `pins_of` on a board record, the reading of `complete`, a complete list that checks all sixteen of the fixture's ends, a complete list that refuses a name it does not have and names one that differs only in case, a list that leaves pins out (12 checked, 4 unlisted, nothing refused), a name on such a list that differs from a listed one only in case (refused, named, counted as checked) beside names that differ in more (unlisted), and that every end is in one count. `tests/test_plan_build.py` holds `counted` on each end, the dotted lines, the text, that the preview's counts are the validator's, and that the preview counts a name the rule refuses as the validator does. `tests/test_validate.py` reads the real registry's board records, skipped where none lists its pins, and holds the printed unlisted count. `tests/test_alternate_pins.py` holds the alternate pin map's words. The board fixtures are made in the tests; they describe no real board. A reader that adds `checked` and `unchecked` to get the number of wire ends now misses the unlisted ones.

Not in this change: a board pin's voltage against a net (a board's domain may give `nominal_v`, one figure, where ADR-0037 compares ranges); a board pin's functions in the I2C checks or the alternate pin map; `scripts/swap_part.py`, which still says a board's pins are not compared.

**Alternatives rejected.**

- **Count an end a partial list does not name as unchecked.** The reason printed beside that count is that the part's record lists no pins, which would be untrue here. The two also end differently: one by adding a pin to a list, the other by writing a list.
- **Refuse an end a partial list does not name.** It would refuse a correct wire to a pin the record's author left out, which OpenPartsCore's ADR-0012 tells a reader not to do.
- **Refuse nothing on a list that leaves pins out, a name in another case included.** Such a list would then catch no mistake at all. The one name it can show to be wrong is the one that differs from a listed name only in case.
- **Pass a name in another case and print a warning.** The validator has no warning line: a manifest passes or is refused. A manifest holding a name the record shows to be wrong would pass, and its build steps would carry that name.
- **Read a list that leaves pins out as no list.** Every end on the board would be unchecked, and the count would no longer say which of them the record does name.
- **Read a board pin's function and voltage in the same change.** A board's 5 V pin has a nominal figure and no range, so the voltage check needs a rule of its own for it.

## ADR-0043 — the net voltage check reads what a board's pad carries; a pad whose voltage is outside the range the pins share is flagged, and a pad is never part of that range

**Date:** 2026-12-28
**Status:** accepted. `scripts/plan_build.py` reads a board pad's voltage through `validate.pin_voltages_of`. Against a registry where no board record states a pad's voltage, a preview changes only by the new key `pads`, an empty list.

**Context.** ADR-0037 gives each net the range its pins share and flags a net whose pins share none. It reads a module's pins. ADR-0042 read a board's pin names and left its voltages out: a board stayed among a net's `unread` refs, and "a board pin's voltage against a net" was listed as not in that change, because a board's domain may give one figure where ADR-0037 compares ranges. So the part that most often feeds a net, the board, was the one part never read, and a 5 V pad wired to a 3.3 V sensor passed without a word.

OpenPartsCore's ADR-0012 says what a board's domain is. It states its voltage in exactly one of two forms: `nominal_v`, one figure, where the source names a voltage and no range; or `min_v` with `max_v`. And: "A module's is the range its pins work at. A board's is what the source says the pad carries. A reader that compares the two must not treat them as the same kind of figure, and must not read `nominal_v` as a range: it has no tolerance, so a check that needs a bound answers "not checked" for that pad and says why." One board record states a voltage so far: `boards/xiao-esp32s3-plus`, whose 5V pad has `nominal_v` 5. Its 3V3 pad states none, because its source writes no figure for it.

**Decision.**

- **A board's pad is read for its voltage, by a reader of its own.** `validate.pin_voltages_of` gives, for a record that lists pins, each pin's stated voltage and its kind: `validate.WORKS_AT` with a range for a module's pin, `validate.CARRIES` with one figure or with a range for a board's pad, and None for a pin or pad that states none. `pin_domains_of` is unchanged and still gives nothing for a board, so the alternate pin map and the swap answer (ADR-0024, ADR-0042) read module records alone, as before.
- **A pad is listed under `pads` and is never part of `pins` or `shared`.** Each net gains `pads`: each end on a board whose record states a voltage, with its `end`, its `part_id`, and `nominal_v` or `range`, the other of the two being null. `pins` and `shared` keep ADR-0037's meaning, the ranges pins work at and the range they all hold. What a pad carries is a different kind of figure, so it narrows nothing.
- **A figure outside the range the pins share is flagged** (Benji's choice, 2026-12-28). The flag is `pad voltage outside range`. The ends of the range are in it, as two ranges that meet at one voltage share it (ADR-0037): 5 V on a pin that works at 3 to 5 V is not flagged. This check needs no bound on the pad: it asks only whether the one voltage the source names is a voltage the pins work at.
- **A figure inside the range is not flagged, and that is not a finding that the pad fits** (Benji's choice). Whether a pad fits needs a bound on how far its voltage is from its figure. No source gives one, and none is assumed. The README and the tool's description say so in those words.
- **Pads on one net that carry no voltage in common are flagged.** The flag is `pad voltages differ`. Two figures must be equal (Benji's choice): a wire joins them, so they are one voltage.
- **A pad's range is held by the same rule as a figure: it is flagged only where it holds no voltage of the shared range, and against another pad only where the two hold none in common.** This rule is the implementer's, not a decision Benji made, and it replaces what he was told when he was asked, that a pad's range would join the pins' ranges. A pad's range that the shared range holds only in part is not flagged, and that is not a finding either. The reason: a board record does not say whether a pad's range is what the pad puts out or what it accepts, since a pad's functions are not read here. A 4.75 to 5.25 V range on a pin that works at 3 to 5 V is a finding if the pad puts that range out, and none if 5 V is fed into it. A range wholly outside is wrong under both readings.
- **A pad that states no voltage is not judged, and its name is not read.** A pad with no domain, and a pad that a board's list does not name, are among the net's `not_stated` ends. A pad named `3V3` with no domain is not read as 3.3 V: a pad's name is not a source (OpenPartsCore ADR-0012). A listed pad's voltage is read whether or not the list is complete: `complete` says which pads the list names, not whether what it says of one is true.
- **A board with no pad list stays among `unread`.** This withdraws one clause of ADR-0042, that a board is always among a net's `unread` refs. The text view's voltage line again says "not read, no pin list", since a board's list is now read here. The I2C lines keep "no module pin list": they still read module records alone.
- **A net carries one flag.** `plan_build.VOLTAGE_FLAGS` lists the three, and `net_flag` picks: `no shared voltage` where the pins hold no voltage in common, as ADR-0037 has it whatever the pads carry; then `pad voltages differ`; then `pad voltage outside range`. That pads differing comes before a pad being outside is Benji's choice (2026-12-28). Every flagged net gets one line in the text view, which names the pads and the pins with what each states, so the line of the first flag does not hide the pads of the second.

**Consequences.** A 5 V pad wired to a pin that works at 1.8 to 3.6 V is flagged, with a line in the text view: `boards/xiao-esp32s3-plus`'s 5V pad on `electronic/sparkfun-15440-bme280-qwiic`'s 3V3 pin is the known answer in the tests. The same pad on `electronic/adafruit-2652-bme280-stemma-qt`'s VIN, 3 to 5 V, is not flagged. A flag still refuses nothing (ADR-0037). Every net of every preview gains `pads`. The eleven shipped projects answer as before but for that key: none names a board whose record lists its pads. A reader that knew only `no shared voltage` now meets two more values of `flag`.

Most pads state no voltage, so most board ends are still not judged, and the check is as good as the records. That is the rule working: absent means unknown.

Not in this change: a pad's functions, so whether a pad feeds a net or is fed by it; whether a pad whose figure is inside the range fits; the I2C checks, the alternate pin map and `scripts/swap_part.py`, which still read module records alone.

**Alternatives rejected.**

- **List a pad's figure and never judge it.** Sound, and it reports nothing: the one wiring error the record can show, 5 V into a 3.3 V pin, would pass in silence. Benji chose the flag.
- **Read a figure as a range with equal ends.** OpenPartsCore's schema refuses that reading in its own words. It would put a figure into `shared` and make a net's shared range one voltage wide, which claims the pad holds that voltage exactly.
- **Assume a tolerance around a figure**, such as 5 percent. An invented number. No source gives one.
- **Put a pad's range among the pins' ranges.** It treats what a pad carries as a range a pin works at. A pad at 4.75 to 5.25 V with a pin at 3 to 5 V would give "shared 4.75 to 5 V" and no flag, an answer that reads as a fit and is not one.
- **Flag a pad's range unless the shared range holds all of it.** Right for a pad that puts its range out and wrong for one that accepts it: an input pad that takes 4.5 to 12 V would be flagged on every 5 V net.
- **Give a net a list of flags.** `flag` is one string or null since ADR-0037, and a reader of it would break. The flagged net's line names every pad and pin, so one flag loses nothing a person reads.
