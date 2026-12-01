NM Mesh to Solid - Fusion add-in (version 0.1.1)
================================================
Turns a mesh body (STL / OBJ / 3MF) into something you can really edit in Fusion.

  Mesh to Solid     One click: the mesh becomes a real solid body. Faceted pins, holes and arcs become
                    true cylinders, cones, spheres and tori, flat areas become single faces, and rounded or
                    chamfered edges are rebuilt as real Fusion fillets and chamfers where it can. Sculpted
                    shapes (figurines, carvings) become one solid with smooth curved faces. Every solid is
                    checked against the mesh volume, and the report tells you what was done. The
                    calculations run beside Fusion, so you can go on working; a small panel shows how far it
                    is, with a Cancel button. (SOLID > CREATE, and in the MESH tab under MODIFY.)
  NM-MeshtoSketch   Cut the mesh with a plane and get the section as a sketch of true lines, arcs and
                    circles with round sizes (R3, D18.5, 1/4"...), ready to extrude. Top / Front / Side,
                    a picked plane or all three at once; drag or tilt the plane and watch the red outline;
                    several cuts in one go; the main sizes are dimensioned for you. (SOLID > CREATE.)

INSTALL (Mac or Windows)
Easiest: double-click "Install on Mac.command" or "Install on Windows.cmd" (next to this file).
It copies the add-in into Fusion's own add-in folder; restart Fusion and it starts by itself.
(The first time, a Mac may say the file is from the internet: System Settings > Privacy &
Security > Open Anyway. Windows: More info > Run anyway.)
Or without the zip, in Terminal on a Mac:
  curl -fsSL https://raw.githubusercontent.com/nvdberg/fusion-addins/main/install-mac.sh | bash -s NMMeshToSolid
in PowerShell on Windows:
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/nvdberg/fusion-addins/main/install-windows.ps1))) NMMeshToSolid
By hand instead: unzip, then in Fusion Shift+S > "+" > "Script or add-in from device" > choose the
NMMeshToSolid folder, switch Run on and tick "Run on Startup".

FIRST USE: ONE-TIME SET-UP (needs internet)
The calculations need numpy, scipy and a few more libraries that Fusion does not have. The first time
you click one of the two commands, the add-in asks to install its engine: a Python of its own with
those libraries. Say Yes and wait for the progress window (one to a few minutes, about 400 MB). After
that it is not asked again, unless a new version needs other libraries (0.1.1 does: say Yes once more).
- Everything goes into one folder and nothing else on the computer is changed:
    Mac      ~/Library/Application Support/NMMeshToSolid
    Windows  %LOCALAPPDATA%\NMMeshToSolid
  To remove it again, delete that folder.
- Nothing about you or your designs is sent. It only downloads: the "uv" tool from github.com, and
  through it Python and the libraries from their public sites.
- If it stops half way (no internet), nothing is broken: click the command again later.

USE
Mesh to Solid: Insert > Insert Mesh (or open the STL), click Mesh to Solid, pick the mesh, OK.
  A simple bracket takes some seconds, a detailed part or a figurine half a minute to a minute. The panel
  shows the progress; you can model on meanwhile, or start the next mesh (it waits its turn). The result is
  one step in the undo list. Read the report: it says how far the solid's volume is from the mesh and which
  steps were used or skipped.
NM-MeshtoSketch: click it, pick the mesh, choose the cut (Top / Front / Side ...), drag the arrow or
  type an offset until the red outline is where you want it, OK. Then extrude the sketch as usual.

GOOD TO KNOW
- Works best on "mechanical" parts: flat faces, holes, pins, slots, fillets, chamfers. Sculpted shapes
  come out as a solid of many small smooth faces: good to cut, combine and machine, not to edit face by face.
- Gaps between parts of a print-in-place model are kept as they are; they are never closed.
- The result is as good as the mesh. Always check the sizes that matter before you cut or print.
- Version 0.1 was made and tested on a Mac. Windows should work the same but has not been tried yet.

UPDATES
A while after Fusion starts, the add-in looks on GitHub for a newer version and asks whether to
install it. Newest versions: https://github.com/nvdberg/fusion-addins/releases

Free to use, no warranty.
