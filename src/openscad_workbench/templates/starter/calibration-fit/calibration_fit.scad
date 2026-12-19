// calibration_fit.scad — find your printer's real fit clearance.
//
// Print both parts. Push the peg into each hole: the tightest one it
// slides into freely is your CLEAR value (per side) in printer.scad.
// Snug-but-forced is a good PRESS value.
include <print.scad>

/* [Test] */
peg_d     = 10;                              // nominal diameter
gaps      = [0, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4]; // clearance per side
plate_t   = 5;
spacing   = 16;

/* [Export] */
part = "all"; // [all, plate, peg]

module plate() {
    n = len(gaps);
    size = [n * spacing, 26, plate_t];
    difference() {
        cube(size);
        for (i = [0 : n - 1]) {
            translate([spacing * (i + 0.5), 10, -EPS])
                cylinder(d = peg_d + 2 * gaps[i], h = plate_t + 2 * EPS);
            // engraved label
            translate([spacing * (i + 0.5), 20.5, plate_t - 0.6])
                linear_extrude(1)
                    text(str(gaps[i]), size = 3.2, halign = "center", valign = "center");
        }
    }
}

module peg() {
    h = 14;
    c = 0.6;  // lead-in chamfer
    cylinder(d = peg_d, h = h - c);
    translate([0, 0, h - c]) cylinder(d1 = peg_d, d2 = peg_d - 2 * c, h = c);
    // grip
    cylinder(d = peg_d + 6, h = 2);
}

if (part == "all" || part == "plate") plate();
if (part == "all" || part == "peg")
    translate(part == "all" ? [-12, 13, 0] : [0, 0, 0]) peg();
