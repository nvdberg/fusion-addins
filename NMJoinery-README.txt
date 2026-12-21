NM Joinery - Fusion add-in (version 0.12.0)
==========================================
CNC-aware box finger joints, tab & slot and mortise & tenon joints.
Each joint is an editable feature in the timeline: double-click it to change it.

INSTALL (Mac or Windows)
Easiest: double-click "Install on Mac.command" or "Install on Windows.cmd" (next to this file).
It copies the add-in into Fusion's own add-in folder; restart Fusion and it starts by itself.
(The first time, a Mac may say the file is from the internet: System Settings > Privacy &
Security > Open Anyway. Windows: More info > Run anyway.)
Or without the zip, one line in Terminal (Mac) or PowerShell (Windows):
  curl -fsSL https://raw.githubusercontent.com/nvdberg/fusion-addins/main/install-mac.sh | bash
  irm https://raw.githubusercontent.com/nvdberg/fusion-addins/main/install-windows.ps1 | iex
Illustrated guide: https://nvdberg.github.io/fusion-addins/

By hand instead:
1. Unzip. You get a folder called "NMJoinery". Put it somewhere it can stay
   (for example Documents/Fusion Add-Ins/NMJoinery).
2. In Fusion: Utilities tab > ADD-INS > Scripts and Add-Ins (or press Shift+S).
3. Click "+" > "Script or add-in from device" and choose the NMJoinery folder.
   (Older Fusion: the "Add-Ins" tab, green plus.)
4. Switch its Run toggle on and tick "Run on Startup".
New buttons: "NM Joint" under SOLID > MODIFY; "NM Lay Flat", "NM Sheet Stock", "NM Drawer",
"NM Small Box", "NM Clone", "NM Cabinet", "NM Cut List", "NM Fit Test" and "NM Check" under SOLID > CREATE;
in the Manufacture workspace "NM Sheet Setup" and "NM Check G-code" (SETUP panel) and "NM Name Trace" (2D panel).

NEW IN 0.12.0
- Glue gap default is now 0.3 mm per side (0.6 mm total): 0.25 was still a little tight in a real
  glue-up. Designs you already have keep their own value. NM Fit Test now tests 0.2 / 0.25 / 0.3 / 0.35.
- NM Sheet Setup, safer cutting:
  - Cut-outs bigger than 50 mm (e.g. a drawer opening) get 2 tabs, so they can't come loose.
  - Holes and cut-outs are cut first ("Through cut, inside"), before the board outlines.
  - Tabs at least 85 mm apart on long sides (fewer tabs to sand off). All new values are fields
    in the dialog: Least spacing, Tab cut-outs over, Tabs per cut-out, Holes first.
  - "Post as it is": keeps the tabs or passes you changed by hand in Fusion CAM, still posts with
    NM's header and every check, and tells you what you changed.
  - Pre-flight check: no G-code while the timeline has an error or a lost reference, a Lay Flat copy
    no longer matches its board, the bit is bigger than the bit the dogbones were made for, or a
    groove would not be cut. "Post anyway (I checked the problems)" overrides it.
  - A file that fails its check after posting is saved as DO-NOT-CUT-<name>.
  - Measured thickness: type what your calipers say; it shows the real glue gap for that sheet.
  - Fit log: every job is logged; mark it too tight / good / too loose in the "Fit log" group.
  - Job sheet: an HTML page next to every G-code file (zero rule, tool, run time, a numbered
    sheet map, parts list, suggested glue-up order, all checks). Opens on a phone, prints well.
  - The posted file is checked for Z0 (spoilboard), nothing cut below it, every board cut free,
    nothing outside the sheet, inch/mm, G54 and Mach4-safe comments. Long tool notes are trimmed.
- NM Check (new): checks the whole design without changing it: bodies that are not a board
  (two boards joined?), boards that touch without a joint, overlaps, the same name in two
  components, timeline problems, Lay Flat problems, and a suggested glue-up order.
- NM Check G-code (new): the same checks for any .tap / .nc file.
- NM Lay Flat: "Name every board" engraves a name on every board, not only drawer boards.

NEW IN 0.11.0
- NM Small Box (new): a quick box in one short dialog, on the NM Drawer engine. Finger joints
  (Finger width, default 12 mm: about 7 fingers on a 76 mm wall), bottom in a groove or finger-jointed,
  dividers, and a lid: finger-joint top, straight lid on top, or sliding lid (along the long or the
  short side, Through or Butt, Slide gap = total play, finger pull slot, round stop corners).
- NM Clone (new): linked copies of a box in a row, a set gap apart (default 1 in).
- NM Sheet Stock: several pieces in one go (a table: length x width x thickness, inches or mm,
  Add / Copy / Delete), named <name>-no1, -no2 ... NM Lay Flat fills all your pieces first
  ("Start on my pieces"), with "Only my pieces (no new sheets)" and its own "Edge margin on my
  pieces" (10 mm). NM Sheet Setup makes one setup per piece, named after it.
- NM Lay Flat: boards with finger joints keep 25 mm from other boards only, not from the sheet
  edge (small pieces fit again). Older finger layouts move closer to the edges on the next
  recompute: run NM Sheet Setup again for those.
- NM Sheet Setup: smart tabs (see below), the last pass at Z0 (the spoilboard top, no longer
  0.01" into it), Offcut line (a straight cut across the left-over strip) and Offcut Split (even
  pieces), slower feed in inside corners, G-code comment lines kept under 100 characters (Mach4
  refuses longer lines and then shows no toolpath), and the posted file read back for names and tabs.
- Dialogs show the other unit in brackets where it helps ("12 mm (0.47 in)").

NEW IN 0.10.0
- Glue gap / side and Router bit at the top of NM Drawer and NM Cabinet (see CLEARANCE below).
- Default glue gap for new designs is now 0.2 mm per side (0.4 mm total play), from a real fit test.
- OK greyed out: the red line now says which field to fix ("Fix: Box > Width") and opens its group.
- NM Drawer: "Box outside minus slides", Multiple (a grid of drawers, each its own size and name),
  Own box length, a Dividers checkbox, and pick a size from the model.
- NM Lay Flat: "Sheet 1 used" keeps a used corner of the first sheet free (e.g. a cut-out fit test).
- NM Fit Test and NM Sheet Setup (new, see below). NM Name Trace no longer cuts the same letters
  several times (one chain per stroke), and its built-in V-bit never takes a tool number you use.
- New drawers and cabinets are placed clear of the models already there.

USE
- SOLID > MODIFY > NM Joint. Select 2 or more boards (solid bodies).
  Every pair that overlaps or touches gets a joint, so a whole box can be done in one go:
    - boards that overlap at a corner  -> finger joint
    - a board end touching a face      -> tabs & slots, or mortise & tenon (Joint dropdown)
- Hover over any setting for a short explanation. "0" means automatic.
- Double-click a joint in the timeline to edit it; the box at the bottom shows the actual sizes.
- Size by: "x board thickness" (finger / tab width = a multiple of the board, default 2),
  "Count per side" or "Fixed width". NM Drawer and NM Cabinet have the same "Finger x board".
- A whole box made by NM Drawer / Cabinet is one NM Joint feature. Double-click it to change one
  joint, several, or all: tick them (or Tick > All joints, Corners, Every joint of Bottom ...),
  change a setting and only the ticked joints change. "Make all like the one shown" copies every
  setting of the shown joint to the other ticked ones. While the dialog is open the ticked joints
  light up in the model: blue = the joint the fields show (the one most ticked joints are like),
  yellow = the other ticked joints. (While the dialog is open the boards show without this
  feature's joints: Fusion shows the model as it was before the feature.)
  Rebuilding a drawer or cabinet keeps these per-joint changes.
- Corners can be plain, dogbone or T-bone (T-bone = the relief runs along the edge, less visible).

NM DRAWER (SOLID > CREATE > NM Drawer)
- One dialog builds a whole drawer or box: the boards, the parameters and the joints.
- Sizes are outside sizes. Sides run full depth, or front/back run full width (Layout).
- Bottom: between the 4 walls, or a loose panel in a groove.
- Joints: finger joints (CNC), or None = plain panels that butt against each other, to join with a
  Domino, dowels or screws (no CNC needed). The sizes are the same either way.
- Units (top of the dialog, also in NM Cabinet): mm or inches. A plain number you type is in
  these units (Units = inch: 16 means 16"); type the unit to use the other one (300mm or 17.75 in).
  Switching converts every plain size. Parameters keep what the dialog shows.
- OK greyed out? The red line under Units says why (e.g. a size too small for the boards) and which
  field to fix ("Fix: Box > Width"); that group opens.
- Glue gap / side and Router bit (right below Box type): what the joints are cut for. Glue gap
  0.3 mm per side = 0.6 mm total play (<name>_jg). Router bit: pick a tool from your Fusion tool
  libraries (its number and description go into the parameter comment and the result message),
  "Document bit nmj_bit", or "Measured / typed size"; then type the caliper size (6.30 mm, 1/4 in).
  It sizes the dogbones, the bottom groove and the dados (<name>_bit). A measured size more than
  0.5 mm off the picked tool is refused. 3/8" and 1/2" bits work: a groove can't be narrower than
  the bit, so a thin bottom or divider then sits loose (the message says so).
- Size from: "Box outside sizes", "Cabinet opening + slides" (below), or "Box outside minus
  slides": type (or pick in the model) the space or the face, the box is that minus the slides.
- Multiple (box sizes): a grid of drawers, up to 6 rows x 4 columns, each its own width, height
  and name in a table. "Own box length": the box sides get their own length, the slides stay a
  catalogue length.
- Options: a top (closed box), dividers in dados, a finger pull, hand hole or rounded top-edge notch in the front,
  a false front with screw holes, and "Lay flat" (see below).
- Engrave part names: each board's name goes on its inside face in a built-in single-line font
  (e.g. "KITCHEN DRAWER 2 L SIDE", shortened on small boards), 6.35 mm letters, clear of joints,
  grooves and pulls. The letters are wire bodies (lines only, nothing is cut): in CAM use Trace or
  Engrave on them with a 60 deg V-bit about 0.75 mm deep. They follow size changes and come along
  on the Lay Flat copies. NM Cabinet does this for its drawers (not the carcass yet).
  Lay Flat lays each board with its name face up.
- "Names + slide marks outside" (under Engrave part names, off by default): the names go on the
  outside faces instead (sides, back, underside of the bottom; the box front only behind a false
  front, never on a face you see). Lay Flat then lays those boards outside face up, so the slide
  line grooves face up too. The groove is 1 mm wide (narrower than the end mills), so a line along
  it ("Left slide line") is cut with the names' V-bit pass (NM Name Trace / NM Sheet Setup). At
  0.75 mm deep a 60 deg V-bit leaves a line about 0.87 mm wide: a centre mark down the groove, not
  the full 1 mm groove.
  Only for drawers with nothing to cut inside: finger joints, bottom
  "Between the 4 walls", no dividers (otherwise the box is greyed out; its tip says why).
- NM Name Trace (Manufacture workspace > 2D panel): one Trace for all the names. Make a milling
  setup on the Lay Flat boards, click NM Name Trace, pick the setup, a 60 deg V-bit (from your tool
  libraries, or the built-in 1/2" one: check its feeds) and the depth (0.75 mm). It adds the Trace
  "Part names" and generates it. Only names lying flat and face up in that setup are used. Run it
  again after a change: the same Trace is updated.
- Dividers: any number front-to-back and/or left-to-right (a sorting grid). Where they cross they
  half-lap (one notched from the top, the other from the bottom) with the same corner choice as the
  joints (dogbones / T-bones). Stock 1/2" (12 mm) or 1/4" (6 mm) ply: for thin dividers the dados
  and notches are cut as wide as the bit (nmj_bit), since a 1/4" bit can't cut a 6.3 mm slot.
- Presets (top of the dialog): type a name under "Save as" and click Save to keep the whole setup
  (e.g. "Kitchen drawer", "Screw sorter"); pick it from the Preset list next time to fill in every
  field. Saving under the same name updates it; "Delete picked" removes one. "Defaults (built in)"
  puts the add-in's own starting values back. Presets are kept in nm_drawer_presets.json in the
  add-in folder.
- Size from a cabinet opening (Size from: "Cabinet opening + slides"): type the opening width,
  height and depth and pick the slides. The box is the opening minus the slide gap on each side,
  minus the gaps above and below; its depth is the slide length (the longest one that fits the
  opening is picked for you). Lee Valley side-mount slides are built in: 61080 soft-close
  (12.7 to 13.5 mm per side, at least 6.4 mm under the drawer, 450/500/550/600 mm, 1 13/16" high),
  100 lb, 100 lb hold-out, 100 lb touch-open and 75 lb (all 12.7 to 13.5 mm per side), and
  200 lb for heavy drawers (19.05 to 19.45 mm per side). Or "No slides".
  Slide position: "Centred on the sides" (default: top of the slide = half the box height + half
  the slide height, and it follows when the box changes) or "Typed" (Lee Valley's sheet uses
  44 mm up). The result message says where both slide members go: the drawer line up from the
  bottom of the box sides (5.2 mm back) and the cabinet line up from the opening bottom
  (= gap below + drawer line, 2 mm back). "Other side-mount" lets you type any gap. The opening sizes become parameters too (drawer_ow, ...).
  "Mark slide lines" (on by default) cuts a shallow groove, 0.5 mm deep and 1 mm high, into the
  outside of both sides on the centre line of the slide (where its screw holes are), from the
  setback to as far from the back. It sits under the slide, so it doesn't show; it is in the Lay Flat copy too.
  Cut it with a V-bit or engraving pass, or set drawer_smw to your bit width (e.g. 6.35 mm).
  Lay Flat normally lays the sides inside face up, so this groove faces down and is not cut.
  "Slide line ticks inside" (on by default for new drawers) adds two short ticks on the slide
  line on the inside of each side, 1/2 in from each end (further in where that falls in the
  finger joint): they are cut with the names' V-bit pass (NM Name Trace). Square them over to the
  outside before glue-up. Not needed (hidden) with "Names + slide marks outside".
- Bank of drawers (opening mode, "Drawers" more than 1): one opening, several drawers stacked
  with nothing between them. Heights "All the same" or "Graduated" (each drawer taller than the
  one above by "Taller by"). Each drawer gets its share of the opening and its own slides; the
  message lists, per drawer, its box height and where its cabinet slide goes (up from the
  opening bottom). With false fronts on, the fronts cover the whole opening with a "Reveal" gap
  between them (default 3 mm). Parameters: bank_* for the whole bank (bank_oh, bank_step,
  bank_t, bank_rev ...), bank_d1_*, bank_d2_* for each drawer. Change bank_oh or bank_step and
  every drawer follows. Each drawer gets its own Lay Flat copy, side by side.
- Drawer face (Front: "Box front is the drawer face"): no separate false front; the front board is
  made bigger and is the face you see, joined to the sides with blind tabs (hidden, slots 0.75 of
  the face deep), through tabs or a butt joint. "Face thick" can differ from the boards, e.g. a
  3/4" (18 mm) face on a 1/2" (12 mm) box: sides, bottom, grooves and dividers start behind the
  face and the depth is slide length + face. In opening mode the face sits Inset (inside the
  opening, 1/8" gap all round; the slides start one face thickness back), Partial overlay (laps
  the opening edges by "Overlap") or Full overlay (covers the cabinet board, 1/16" short of its
  outer edge). With a face the box is 1" lower than the opening top and 1/4" above its bottom.
  A bank of drawers gets faces with a 1/8" reveal between them.
- Every size becomes a design parameter with the box's name in front (e.g. drawer_w, drawer_h,
  drawer_t). Change them in Modify > Change Parameters and the whole box, joints included, follows.

NM CABINET (SOLID > CREATE > NM Cabinet)
- One dialog builds a whole frameless cabinet: sides, bottom, top, back, base and what goes inside,
  with tab joints between the carcass boards and the back in a groove.
- Router bit and Glue gap / side at the top, as in NM Drawer (<name>_bit, <name>_jg). They size
  the tab joints, the back groove (back + 2 x gap wide, never narrower than the bit) and the
  drawers inside it. A bit wider than the back groove needs: the message says the back sits loose.
- Joints: tab joints (CNC), or None = plain panels for a Domino, dowels or screws. With None the
  top (or the stretchers) sits on top of the sides and the bottom under them, both full width, so
  a load on top rests on the sides, not on the joints. (With a toe kick notched into the sides,
  the sides run to the floor and the bottom stays between them.) Shelves and the kick board sit
  between the sides. The drawers follow the same choice.
- Base: toe kick notched into the sides, a separate plinth, or none (wall cabinet, legs).
- Top: a full panel, or two stretchers (front and back) to go under a counter top.
- Back: a thin panel (1/4" ply) in a groove, set in from the back edge; or a solid board
  (default the board thickness) between the sides, top and bottom, flush with the back edges,
  tabbed in with tab joints. With stretchers, the back stretcher then sits on the solid back.
- Hanging rails (grooved back, optional): two rails inside at the back, one under the top and
  one on the bottom, board thickness, flush with the back edge, for screwing the cabinet to the
  wall. The grooved back then sits right in front of them. Rail height in the dialog (90 mm).
- Sections (1 to 4, top to bottom), with a fixed shelf between them. Each one holds:
    Drawers       a bank of drawers (NM Drawer) with Lee Valley slides (default), another
                  side-mount slide, or no slides. Heights all the same or graduated.
    Doors         overlay doors over the section: one, two, or Auto (two when wider than 600 mm),
                  with shelves behind them.
    Open shelves  fixed shelves (tabbed into the sides) or loose ones on 5 mm shelf pins
                  (32 mm hole rows, 37 mm from the front and back; a loose shelf sits on the
                  nearest row).
  Type the height of every section but the bottom one; the bottom one gets what is left.
- Fronts: doors and drawer faces sit Inset (default, inside the openings with a 1/8" gap),
  Partial overlay or Full overlay, as in NM Drawer. Drawer fronts: the box front is the face
  (default) or a separate false front (full overlay). "Front thick" (18 mm) is the thickness of
  the doors and the drawer faces, so the drawers get 3/4" faces on 1/2" boxes.
- Slide lines: with "Mark slide lines" on in the drawer preset (the default), the cabinet sides get
  the partner groove on the inside (0.5 mm deep, 1 mm high), on the centre line of each cabinet
  slide member, from its setback (+ the face for inset faces) one slide length back. It lines up
  exactly with the groove on the drawer, follows every size change, and is in the flat copy too.
- Every size is a parameter (<name>_w, <name>_h, <name>_d, <name>_s1 ...): change the width or
  depth in Change Parameters and the boards, drawers and fronts follow.
- Lay flat: one flat copy of the carcass and one per drawer, side by side, for CAM.
- Not yet: hinge holes, face frame, wooden runners for drawers without slides.

NM LAY FLAT (SOLID > CREATE > NM Lay Flat)
- Pick boards, or whole components (a cabinet, a drawer): you get a copy of each board laid flat,
  inside face up, long side along X, in a new component next to the model. Use that component for CAM.
- Layout "In a row": the boards one after the other.
- Layout "Nested on sheets": the boards are packed on sheets, one row of sheets per thickness.
  - Sheets lie as on the machine: width left to right (X), length front to back (Y), each sheet's
    front-left-bottom corner = XY0 in NM Sheet Setup. The boards' long side (grain) runs front to back.
    Sheets of one thickness go on to the right (+X), the next thickness behind them (+Y), next to the
    model as before.
  - Fill from: Front-right (default), Front-left, Back-right or Back-left. The boards go in rows across
    the whole width from that end (front = low Y = the edge nearest you), each row starting on that
    side, so what is left is one clean strip across the far end. On your own start sheet a cut-away
    part stays free: the rows beside it are narrower, past it they take the whole width again.
  - Sheet: 4 x 8 ft, 5 x 5 ft Baltic birch, 4 x 4 ft, 2 x 4 ft, 2440 x 1220, 2500 x 1250 mm, or Custom size
    (Length = front to back, Y; Width = left to right, X).
  - Bit: the spacing becomes the bit diameter + 2 mm (1/4" bit -> 8.35 mm). Pick "Minimum distance"
    (or just type in Spacing) to set your own distance.
  - Boards with finger joints get at least 25 mm around them so the notch waste stays attached (at the
    normal spacing the neighbour's cut frees the small waste piece in each notch and it comes loose
    next to the part). "At least": each finger board keeps its own room, so two finger boards side
    by side end up about 42 mm apart. Plain boards keep the normal spacing between them. A spacing of
    25 mm or more changes nothing. A finger board that only fits the sheet with the normal spacing
    keeps it (a note says so); one too big for any sheet lies beside the sheets with the normal
    spacing and is not counted in the note. A board whose outline cannot be read keeps the normal
    spacing and is named in a note.
  - Edge margin: kept free between the sheet edge and the boards (default 20 mm). The bit cuts
    outside the boards, so the strip left to clamp is the margin minus the bit diameter.
  - Turn boards 90 deg: off = the long side (grain) stays along the sheet length.
  - Leftovers first: pieces you have lying around, used before new sheets, e.g.
    600 x 900; 450 x 1200 x 18   (length x width [x thickness], length front to back; plain numbers
    are mm, 24 in x 30 in works).
    Without a thickness a piece can take boards of any thickness (once).
  - Each sheet / leftover is a clear glass body "Sheet 1 - 18 mm" under the boards (you see the boards
    and names through it): in CAM pick it as stock (Setup > Stock > From solid). Outlines count as
    rectangles (fingers included). The nesting keeps the biggest clean offcut it can on the last sheet.
- Start on sheet (nested, optional): fill a part-used sheet of your own first. Make one with
  NM Sheet Stock (SOLID > CREATE): a 4 x 8 ft sheet (or another size) in a component "Sheet stock",
  100 mm behind your model (not on it), width along X, length along Y (the component origin is the
  sheet's front-left-bottom corner), as thick as the boards you selected first (else 12 mm). Sketch on its top face and
  Extrude > Cut away what is already used (corners, notches, slanted cuts, holes all count). In
  Lay Flat pick the boards, choose Nested on sheets, click in "Start on sheet" and pick your sheet.
  Boards of its thickness (within 0.3 mm) nest in what is left, the edge margin away from every
  edge (cut edges too), and land on your sheet; the rest go on new sheets ("Sheet 2 - 12 mm", ...).
  Your sheet stays your own body; NM Sheet Setup uses it as the stock for the boards on it.
  Cut more off later: the boards move on the next recompute. Fusion only sees cuts BEFORE the Lay
  Flat in the timeline (drag a later cut in front, then Edit NM Lay Flat + OK).
  Show sheets (nested, on by default): untick to hide the sheet bodies, your start sheet too. A sheet and
  the boards fill the same space, which Fusion shows as camo stripes. Hidden sheets are still the CAM
  stock in NM Sheet Setup. A sheet's light bulb in the browser works as well.
  Nothing picked = Lay Flat works as before. Flats made with the older "Sheet 1 used" fields keep
  that used part (change it in Change Parameters: bw, bh, bx, by, bt).
  CHECK before cutting: with a cut-away corner, the CAM setup's XY zero (stock box corner) can be
  in the air. Check the origin in the setup.
- The copies follow every size change of the boards (re-nested). Double-click the feature to change
  the layout, sheet, bit, leftovers or spacing.

NM SHEET STOCK (SOLID > CREATE > NM Sheet Stock)
- Your own pieces of sheet (offcuts, part sheets) as bodies to nest on. Type a Name (e.g.
  offcut-13Dec) and the Number of pieces, then one row per piece: Length (front to back, along the
  grain), Width, Thickness ("16.5 in" or "406 mm"; a plain number is mm). Copy repeats a row,
  Standard size fills a row with a whole sheet. OK makes them all, named offcut-13Dec-no1, -no2 ...,
  in a row behind the model, each with its front-left corner as XY0.
- In NM Lay Flat (Nested) pick them under "Start on my pieces" (pick the "Sheet stock ..." component
  for all of them). Tick "Only my pieces" to never open a new sheet: what does not fit is listed.
- Cut away what is already used on a piece (sketch on its top, Extrude > Cut) before Lay Flat.

NM SMALL BOX (SOLID > CREATE > NM Small Box)
- A quick box: outside Width x Depth x Height, Thickness (12 mm), finger joints or butt, bottom in
  a groove or finger-jointed, Dividers across / along (in dados).
- Lid: Finger joint (a closed box), Straight (a panel on top, adds its thickness to the height) or
  Sliding: Lid groove (default the lid thickness), Above groove (1/4"), Lid slides along the long
  (default) or short side, Slide = Through (out at both ends) or Butt (stops at the far wall),
  Slide gap = total play (0.6 mm: 0.3 above + 0.3 below), Finger pull (a 20 mm slot at the pull end,
  1/3 of the lid deep; Lay Flat lays that lid top up), Round lid corners (Butt).
- Engrave names: the lid only gets a name with "Name on lid" ticked, never with a finger pull.
- Every size is a parameter: Change Parameters resizes it; double-click the feature to edit.

NM CLONE (SOLID > CREATE > NM Clone)
- Pick a box (component), set Copies and the Gap between (outside to outside, default 1 in) and the
  direction. The copies are linked: resize one, all follow (their places stay; Lay Flat nests them
  anyway).

NM CUT LIST (SOLID > CREATE > NM Cut List)
- A list of every board: part names, quantity, length x width x thickness. Boards of the same
  size in the same component are counted together (Left, Right x 2).
- Pick a cabinet, a drawer or single boards, or nothing for the whole design. Hidden boards
  and Lay Flat copies are left out.
- The size is the blank you cut: fingers and tabs included, length = the longest side.
- Units mm or inch (inch to the nearest 1/32"). Per thickness: the total area and a rough
  sheet count (4 x 8 ft or 5 x 5 ft; area + 15 %, not a nesting).
- Save CSV writes it as a file for Excel, Numbers or Google Sheets.

NM FIT TEST (SOLID > CREATE > NM Fit Test)
- Before a real job: measure the sheet with calipers, type that thickness and the bit. It makes a
  small plate, already flat for CAM: one column per glue gap (default 0, 0.1, 0.2, 0.3 mm per
  side) with finger slots, round holes (option) and blind slots (option), each engraved with its
  gap, plus a strip and a peg from the same sheet. Cut it, try the strip and peg in each slot and
  use the gap that fits as the Glue gap / side.

NM SHEET SETUP (Manufacture > SETUP > NM Sheet Setup)
- One CAM setup per thickness, or per sheet when Lay Flat nested the boards (the sheet body is the
  stock). Origin: front-left corner of the stock, Z0 = stock bottom = the spoilboard. Operations in
  cutting order: part names (Name Trace, V-bit), grooves and dados (pocket, or slot when as wide as
  the bit), through cut (contour on each board, holes included, last pass at Z0 = the spoilboard top).
- Warns about grooves on the face that is down: the router cuts from the top only, so they are
  not cut. Turn that board over, or (drawer slide line) use the ticks inside.
  A slide line groove with its "slide line" line (names outside) is listed as info: the V-bit
  name trace marks its centre line, not the end mill. When the line no longer matches the groove
  (sizes changed with Change Parameters) it is a warning: edit the drawer so it is drawn again.
- Tabs (tick "Tabs"): 8 mm long, 3.2 mm (1/8") high, rectangular. They go only on the straight
  outside edges of a board, at least one bit diameter + half a tab away from a corner or a finger
  wall, and on a finger edge in the middle of a finger tip; never in a notch, on a curve or on a hole.
  How many: one per 300 mm of the board's edge, at least 2, both long sides always held; a narrow
  part (under 40 mm) gets one at least every 200 mm along its long sides. A board that cannot get
  them all (no straight edge there) is listed with a warning, e.g. "Front: 3 of 4 tabs".
  The tab spots are points in the sketch "NM tab points - <setup>": drag one and regenerate the
  through cut to move a tab. Run NM Sheet Setup again after a re-nest (the points do not follow).
  With tabs the through cut ends with a thin 0.06" last pass. The through-cut stepdown is now
  0.25" by default (your saved value still wins).
  An older Fusion that refuses these manual tabs gets the old tabs every 200 mm (3.2 mm high) and a
  warning: check every tab in Simulate. A Fusion that lacks one of the through-cut settings sets the
  rest and names the missing one (with a line starting with "!"); without the tab size settings there
  are no tabs at all, said loudly.
  Known, left as it is: the tab height counts from the through cut's bottom, 0.01" below the stock,
  so about 2.95 mm of wood holds each tab. When a re-nest gives fewer sheets, the setups and tab
  sketches of the sheets that are gone stay behind: delete them by hand.
- Writes one G-code file per setup with every tool as number + description in the header.
  Pick your own post processor. Always check the toolpaths in Simulate and the tools in the header
  against the bits in your collet before cutting.
- After writing, the file is read back: every engraved name must lie inside its own board's through
  cut, at least 0.5 mm from the edge. "Names checked: 20 inside their boards" = fine. "NAMES OFF THEIR
  BOARDS" = do not cut that file: post the names and the through cut again from the same layout.
  "NAMES NOT IN THE FILE" = names were made but the V-bit does not cut in the file: check the Part
  names operation and post again. Posts that write "T51" without M6 (the Avid post with "Use M6"
  off) are read too.
- With tabs on, the file is also read back for the tabs: on each board's last lap every lift over a
  tab is counted and compared with the tabs planned. "Tabs checked: 15 boards, 62 tabs in the
  G-code as planned" = fine. "TABS NOT AS PLANNED" names the boards with too few, too many or none
  (stale tab points after a re-nest and Regenerate, tabs dropped by Fusion): run NM Sheet Setup again.
- Files posted by hand (or VCarve): checks/check_posted.py <file> [<file2>] [--top <mm>] does the
  same two checks (names inside their boards across one or two files; tab lifts per board against
  the tab rule) and prints a plain report; exit code 1 when something needs a look.

CLEARANCE (how tight the joint is)
- Gap = clearance per side, default 0.3 mm for new designs (0.2 mm in 0.10-0.11, 0.1 mm before).
- Global ticked = the joint uses the design parameter nmj_gap. Change nmj_gap in
  Modify > Change Parameters to loosen or tighten every joint at once.
- Change the Gap number on one joint to set that joint on its own.
- Cut a test joint first (NM Fit Test): too tight -> bigger gap, too loose -> smaller.
- NM Drawer and NM Cabinet have their own Glue gap and Router bit (<name>_jg, <name>_bit);
  older drawers and cabinets keep following nmj_gap / nmj_bit until you change them.
- The cutter size is nmj_bit (default 1/4" = 6.35 mm); Corners = Dogbones lets a round bit
  make square inside corners.

UPDATES
A while after Fusion starts, the add-in looks on GitHub for a newer version
(github.com/nvdberg/fusion-addins/releases). If there is one it asks:
  Yes = install it now (downloads it, replaces its own files, keeps your presets and last
        settings), then restart Fusion.   No = skip this version.   Cancel = ask next time.
Only the public releases are read, nothing is sent, no account needed.
This works when the add-in was put in by the installer (Fusion's own add-in folder). Added by
hand from another folder: it offers the download page instead; run the installer from the new
zip, or Stop, copy the new files over the old ones (keep nm_drawer_presets.json), and Run.

REMOVE
Scripts and Add-Ins > NMJoinery > Run off, untick Run on Startup. Then quit Fusion and delete the
NMJoinery folder (installer: Mac ~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns,
Windows %APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns).
