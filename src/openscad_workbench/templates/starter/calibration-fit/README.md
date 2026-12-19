# Calibration fit test

Peg + plate with holes from 0 to 0.4 mm clearance. Sets `CLEAR` and `PRESS` in `printer.scad`.

- Print both parts in the filament you use most, with your normal slicer profile.
- Push the peg into each hole. The tightest hole it slides into freely is `CLEAR` (per side);
  the one it presses into and holds is `PRESS`.
- Write the result here (filament, date, values) and in `printer.scad`, then `wb build --force`.
- Reprint this test when switching to a filament you need tight fits in.
