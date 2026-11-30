NM Mesh to Solid - Fusion add-in (version 0.1.0)
================================================
Turns a mesh body (STL / OBJ / 3MF) into something you can really edit in Fusion.

  Mesh to Solid     One click: the mesh becomes a real solid body. Faceted pins, holes and arcs become
                    true cylinders, chamfers become cones, flat areas become single faces, and rounded or
                    chamfered edges are rebuilt as real Fusion fillets and chamfers where it can. Every
                    solid is checked against the mesh volume, and the pop-up tells you what was done.
                    (SOLID > CREATE, and in the MESH tab under MODIFY.)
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
those libraries. Say Yes and wait for the progress window (a few minutes, about 300 MB). After that
it is never asked again.
- Everything goes into one folder and nothing else on the computer is changed:
    Mac      ~/Library/Application Support/NMMeshToSolid
    Windows  %LOCALAPPDATA%\NMMeshToSolid
  To remove it again, delete that folder.
- Nothing about you or your designs is sent. It only downloads: the "uv" tool from github.com, and
  through it Python and the libraries from their public sites.
- If it stops half way (no internet), nothing is broken: click the command again later.

USE
Mesh to Solid: Insert > Insert Mesh (or open the STL), click Mesh to Solid, pick the mesh, OK.
  A simple bracket takes some seconds, a detailed part a minute or more. Read the pop-up: it says how
  far the solid's volume is from the mesh and which steps were used or skipped.
NM-MeshtoSketch: click it, pick the mesh, choose the cut (Top / Front / Side ...), drag the arrow or
  type an offset until the red outline is where you want it, OK. Then extrude the sketch as usual.

GOOD TO KNOW
- Works best on "mechanical" parts: flat faces, holes, pins, slots, fillets, chamfers. Organic shapes
  (figurines, terrain) come out as many small faces or are left alone.
- Gaps between parts of a print-in-place model are kept as they are; they are never closed.
- The result is as good as the mesh. Always check the sizes that matter before you cut or print.
- Version 0.1 was made and tested on a Mac. Windows should work the same but has not been tried yet.

UPDATES
A while after Fusion starts, the add-in looks on GitHub for a newer version and asks whether to
install it. Newest versions: https://github.com/nvdberg/fusion-addins/releases

Free to use, no warranty.
