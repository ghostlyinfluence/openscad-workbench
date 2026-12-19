// printer.scad: the printer this workspace's models are made for.
// Every model gets these numbers through `include <print.scad>`. Edit freely.
// Started from the openscad-workbench "generic" profile: fill in your printer and slicer.

PRINTER = "My printer";

// ---------- Machine and slicer ----------
// Copy these from your slicer's printer and process settings.
NOZZLE    = 0.4;              // nozzle diameter (mm)
LINE      = 0.42;             // extrusion line width (the slicer's default line width)
LAYER     = 0.2;              // layer height (mm)
BED       = [220, 220, 250];  // build volume X, Y, Z (mm); `wb check` fails when a part won't fit

// ---------- Fit calibration ----------
// Print projects/calibration-fit, then set these to what you measured.
CLEAR     = 0.15;             // sliding / removable fit gap, per side (uncalibrated guess)
PRESS     = 0.05;             // press fit gap, per side (uncalibrated guess)
HOLE_COMP = 0.15;             // added to vertical hole diameters (set 0 if the slicer compensates holes)

// ---------- Curve resolution ----------
// Fine enough for printing. Raise $fs temporarily if previews get slow.
$fa = 2;
$fs = 0.4;
