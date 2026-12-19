// printer.scad: the printer this workspace's models are made for.
// Every model gets these numbers through `include <print.scad>`. Edit freely.
// Started from the openscad-workbench "bambu-a1-mini" profile.

PRINTER = "Bambu Lab A1 mini";

// ---------- Machine and slicer ----------
// Bambu Lab A1 mini, 0.4 mm nozzle, Bambu Studio "0.20mm Standard @BBL A1M" process profile.
// Slicer facts these numbers rely on: line width 0.42, 2 wall loops, 5 top / 3 bottom
// layers, 15% grid infill, elephant-foot compensation 0.075 (the slicer handles it),
// XY hole compensation 0 (so HOLE_COMP below does it), supports off by default.
NOZZLE    = 0.4;              // nozzle diameter (mm)
LINE      = 0.42;             // extrusion line width
LAYER     = 0.2;              // layer height (mm)
BED       = [180, 180, 180];  // build volume X, Y, Z (mm); `wb check` fails when a part won't fit

// ---------- Fit calibration ----------
// Print projects/calibration-fit, then set these to what you measured.
CLEAR     = 0.15;             // sliding / removable fit gap, per side (uncalibrated guess)
PRESS     = 0.05;             // press fit gap, per side (uncalibrated guess)
HOLE_COMP = 0.15;             // added to vertical hole diameters (printed holes come out small)

// ---------- Curve resolution ----------
// Fine enough for printing. Raise $fs temporarily if previews get slow.
$fa = 2;
$fs = 0.4;
