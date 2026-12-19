// print.scad: FDM helpers from openscad-workbench.
//
//   include <BOSL2/std.scad>
//   include <print.scad>
//
// The printer numbers (NOZZLE, LINE, LAYER, BED, CLEAR, PRESS, HOLE_COMP, $fa, $fs)
// come from printer.scad in your workspace; `wb init --printer ...` makes one.
// A workspace can replace this whole file with its own lib/print.scad.
include <printer.scad>

SOLID_WALL = 4 * LINE;        // thinnest wall that prints fully solid (2 loops each side)
MIN_WALL   = 2 * LINE;        // thinnest wall worth drawing at all

EPS = 0.01;  // overlap so difference() never leaves coincident faces

// ---------- Dimension helpers ----------
function walls(n)  = n * LINE;                            // n perimeters thick
function layers(n) = n * LAYER;                           // n layers tall
function to_layer(h) = ceil(h / LAYER - 1e-6) * LAYER;   // round a height up to a whole layer
function fit(kind = "slide") =
    kind == "press" ? PRESS :
    kind == "slide" ? CLEAR :
    kind == "loose" ? 2 * CLEAR :
    assert(false, str("fit(): unknown kind ", kind));

// ---------- Metric hardware (ISO) ----------
// [name, d, clearance hole, cap head d, cap head h, nut across-flats, nut h, heat-set insert hole]
// Insert holes match common brass inserts (CNC Kitchen style); check your vendor's sheet.
_HW = [
    ["M2",   2.0, 2.4,  3.8, 2.0,  4.0, 1.6, 3.2],
    ["M2.5", 2.5, 2.9,  4.5, 2.5,  5.0, 2.0, 3.6],
    ["M3",   3.0, 3.4,  5.5, 3.0,  5.5, 2.4, 4.0],
    ["M4",   4.0, 4.5,  7.0, 4.0,  7.0, 3.2, 5.6],
    ["M5",   5.0, 5.5,  8.5, 5.0,  8.0, 4.7, 6.4],
    ["M6",   6.0, 6.6, 10.0, 6.0, 10.0, 5.2, 8.0],
];
function hw(size) =
    let (r = [for (h = _HW) if (h[0] == size) h])
    assert(len(r) == 1, str("unknown screw size ", size))
    r[0];

// ---------- Cutters ----------
// Every cutter "drills down" from z = 0 into -z.
// Move it to the face you drill from, then use it inside difference().

// Clearance hole. head = "none" | "cap" (counterbore) | "flat" (90° countersink).
module screw_hole(size = "M3", depth = 10, head = "none") {
    s = hw(size);
    translate([0, 0, -depth - EPS]) cylinder(d = s[2] + HOLE_COMP, h = depth + 2 * EPS);
    if (head == "cap") {
        translate([0, 0, -s[4]]) cylinder(d = s[3] + 2 * CLEAR, h = s[4] + EPS);
    } else if (head == "flat") {
        dk = 2.24 * s[1] + 2 * CLEAR;          // ISO 10642 head + clearance
        cs = (dk - s[2]) / 2;                  // 90° cone depth
        translate([0, 0, -cs]) cylinder(d1 = s[2], d2 = dk, h = cs);
        cylinder(d = dk, h = EPS);
    } else {
        assert(head == "none", str("screw_hole(): unknown head ", head));
    }
}

// Pocket for a brass heat-set insert.
module insert_hole(size = "M3", depth = undef) {
    s = hw(size);
    d = is_undef(depth) ? 2 * s[1] + 0.5 : depth;
    translate([0, 0, -d - EPS]) cylinder(d = s[7], h = d + 2 * EPS);
}

// Hex nut pocket (flats on ±Y).
module nut_trap(size = "M3", depth = undef) {
    s = hw(size);
    d = is_undef(depth) ? s[6] + CLEAR : depth;
    af = s[5] + 2 * CLEAR;
    translate([0, 0, -d]) cylinder(d = af / cos(30), h = d + EPS, $fn = 6);
}
