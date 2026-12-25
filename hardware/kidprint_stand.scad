// KidPrint stand: Raspberry Pi 5 + Camera Module 3 (standard lens) + LED strip,
// one freestanding unit for the right-hand side of a Prusa MINI.
//
// Open in OpenSCAD (2021.01 or newer), pick a part, press F6, export STL.
// Every part is already in its print orientation, needs no supports and fits 180 x 180 mm.
//
// Board sizes come from Raspberry Pi's mechanical drawings. Units: mm.
// Assembled axes: X = left/right seen from the bed, Y = up, Z = towards the bed.

part = "assembly"; // [assembly, base, base_plate, body, lid, head, head_cover]
tilt = 55;         // [0:5:75] camera tilt in the assembly preview
show_electronics = true;

/* [Fit] */
base_h = 80;         // raise or lower the camera
led_w = 10.6;        // LED strip width + 0.6
gap = 0.3;           // clearance between mating parts
m3_clear = 3.4;
m3_thread = 2.8;     // M3 screws cut their own thread in this hole
m3_nut_af = 5.8;     // across flats
pi_pin = 2.4;        // pins through the Pi's 2.7 mm holes

/* [Hidden] */
$fn = 48;
e = 0.01;

// body
bw = 68; bl = 155; bd = 29; wall = 2.5; top_t = 3; bot_t = 5; lid_t = 2.4;
pi_l = 85; pi_w = 56; pcb = 1.5; standoff = 4.5;
pi_x = -bw/2 + wall + 2.2;           // USB-C edge of the board
pi_top = bl - top_t - 9.5;           // microSD edge of the board
pcb_z = wall + standoff;             // underside of the board
function pi_pos(px, py) = [pi_x + py, pi_top - px];
pi_holes = [[3.5, 3.5], [61.5, 3.5], [3.5, 52.5], [61.5, 52.5]];
lid_screws = [[-28, bl-7], [28, bl-7], [-27.75, 24], [27.75, 24]];
base_bolts = [[-28, 7.5], [28, 7.5], [-28, 22.5], [28, 22.5]];
ear_t = 5; piv_y = 12; piv_z = 20;   // tilt pivot, above the body top / from the back

// head
hw = 120; h_lo = -14; h_hi = 23; hd = 17; face = 3.2; cover_t = 2.4;
lens_x = -12; lens_tip = 1.0; cam_front = lens_tip + 7.45; cam_pcb = 1.12;
cam_lo = -9.46; cam_hi = 14.4;       // board edges relative to the lens; ribbon at cam_lo
cam_holes = [[-10.5, -0.1], [10.5, -0.1], [-10.5, 12.4], [10.5, 12.4]];
head_screws = [[-52, 0], [52, 0]];
lug_t = 5; hp_u = h_lo - 8; hp_f = 8; // pivot in head coordinates

// base
top_x = 40; top_back = -6; top_front = 37; foot_x = 75; foot_back = -75; foot_front = 55;
bwall = 2.4; btop = 4; plate_t = 3;
plate_screws = [for (x = [-1, 1], z = [foot_back + 20, foot_front - 14]) [x*(foot_x - 15), z]];

module rrect(x0, y0, x1, y1, r) {
  hull() for (x = [x0+r, x1-r], y = [y0+r, y1-r]) translate([x, y]) circle(r);
}
module slot(len, w, h) { // rounded slot along Y, centred
  translate([0, 0, -e]) linear_extrude(h + 2*e) hull() for (s = [-1, 1]) translate([0, s*(len-w)/2]) circle(w/2);
}
module oct(r, h) { rotate(22.5) cylinder(r = r/cos(22.5), h = h, $fn = 8); }
module nut(h) { cylinder(d = m3_nut_af/cos(30), h = h, $fn = 6); }
module chamfered(x0, y0, x1, y1, r, h, c = 1) { // chamfered edge on the print bed
  hull() {
    linear_extrude(e) rrect(x0+c, y0+c, x1-c, y1-c, r);
    translate([0, 0, c]) linear_extrude(h - c) rrect(x0, y0, x1, y1, r);
  }
}

// ---------------------------------------------------------------- body: Pi case
module body() {
  difference() {
    union() {
      difference() {
        chamfered(-bw/2, 0, bw/2, bl, 5, bd);
        translate([0, 0, wall]) linear_extrude(bd) rrect(-bw/2+wall, bot_t, bw/2-wall, bl-top_t, 3);
      }
      // tilt ears
      for (s = [-1, 1]) translate([s > 0 ? bw/2-ear_t : -bw/2, 0, 0]) hull() {
        translate([0, bl-top_t, 1]) cube([ear_t, top_t, bd-1]);
        translate([0, bl+piv_y, piv_z]) rotate([0, 90, 0]) oct(6.5, ear_t);
      }
      // the rounded top corners meet the ears with solid blocks
      for (s = [-1, 1]) translate([s > 0 ? bw/2-ear_t : -bw/2, bl-8, 1]) cube([ear_t, 8, bd-1]);
      // Pi standoffs with locating pins
      for (h = pi_holes) translate(concat(pi_pos(h[0], h[1]), wall-e)) {
        cylinder(d = 6, h = standoff+e);
        cylinder(d = pi_pin, h = standoff+pcb+1.2);
        translate([0, 0, standoff+pcb+1.2]) cylinder(d1 = pi_pin, d2 = pi_pin-0.8, h = 0.5);
      }
      // lid screw posts, tied into the side walls
      for (p = lid_screws) translate([p[0], p[1], 1]) {
        cylinder(d = 7, h = bd-1);
        translate([p[0] > 0 ? 0 : -bw/2-p[0]+1, -3.5, 0]) cube([bw/2-abs(p[0])-1, 7, bd-1]);
      }
    }
    for (p = lid_screws) translate([p[0], p[1], bd-13]) cylinder(d = m3_thread, h = 14);
    // ribbon + LED wire notch in the top, closed by the lid
    translate([lens_x-15, bl-top_t-e, bd-10]) cube([22, top_t+1, 11]);
    // USB-C plug
    translate([-bw/2-1, pi_top-11.2, pcb_z+pcb+1.6]) rotate([90, 0, 90]) linear_extrude(wall+2)
      rrect(-6.75, -4.25, 6.75, 4.25, 2.5);
    // cable opening down into the base
    for (x = [-22, 2]) translate([x, -1, 7.5]) cube([20, bot_t+2, bd]); // open to the lid: no bridging
    for (b = base_bolts) translate([b[0], -1, b[1]]) rotate([-90, 0, 0]) {
      cylinder(d = m3_clear, h = bot_t+2);
      translate([0, 0, 1+bot_t-2.6]) rotate(30) nut(3);
    }
    // tilt screws, nuts on the inside
    for (s = [-1, 1]) translate([s*(bw/2-ear_t), bl+piv_y, piv_z]) rotate([0, s*90, 0]) {
      translate([0, 0, -1]) cylinder(d = m3_clear, h = ear_t+2);
      translate([0, 0, -e]) nut(2.6);
    }
    // vents: 2.8 mm, too narrow for small fingers
    for (x = [-18:7:17], y = [pi_top-46, pi_top-19]) translate([x, y, 0]) slot(20, 2.8, wall);
    for (y = [pi_top-55:7:pi_top-12]) translate([bw/2-wall-1, y, 17]) rotate([90, 0, 90]) slot(12, 2.8, wall+2);
    // cable-tie slots for the power cable
    for (y = [44, 52]) translate([-bw/2-1, y, 12]) rotate([90, 0, 90]) linear_extrude(wall+2) square([2.2, 5], center = true);
  }
}

// ---------------------------------------------------------------- lid (outside face down)
module lid() mirror([1, 0, 0]) {
  difference() {
    union() {
      chamfered(-bw/2, 0, bw/2, bl, 5, lid_t);
      translate([0, 0, lid_t-e]) linear_extrude(2) difference() { // locating lip
        rrect(-bw/2+wall+gap, bot_t+gap, bw/2-wall-gap, bl-top_t-gap, 3);
        rrect(-bw/2+wall+gap+1.6, bot_t+gap+1.6, bw/2-wall-gap-1.6, bl-top_t-gap-1.6, 2);
        for (p = lid_screws) translate(p) square([14, 8.5], center = true);
        translate([lens_x-16, bl-top_t-6]) square([24, 10]);
      }
      // posts that hold the Pi down; the 4th corner is left free for the ribbon
      for (i = [1:3]) translate(concat(pi_pos(pi_holes[i][0], pi_holes[i][1]), lid_t-e)) cylinder(d = 5.5, h = bd-pcb_z-pcb-0.25);
    }
    for (i = [1:3]) translate(concat(pi_pos(pi_holes[i][0], pi_holes[i][1]), lid_t+bd-pcb_z-pcb-0.25-3)) cylinder(d = 3.1, h = 4);
    for (p = lid_screws) translate([p[0], p[1], -1]) cylinder(d = m3_clear, h = lid_t+2);
    // smile + vents
    translate([0, 116, -1]) linear_extrude(lid_t+2) intersection() {
      difference() { circle(20); circle(17.2); }
      translate([-16, -20]) square([32, 14]);
    }
    for (x = [-14:7:14]) translate([x, 76, 0]) slot(24, 2.8, lid_t);
  }
}

// ---------------------------------------------------------------- head (face down)
// drawn as seen from the bed, z = depth behind the face; mirrored for printing
module head() mirror([1, 0, 0]) head_view();
module head_view() {
  difference() {
    union() {
      difference() {
        chamfered(-hw/2, h_lo, hw/2, h_hi, 8, hd);
        translate([0, 0, face]) linear_extrude(hd) rrect(-hw/2+2.4, h_lo+2.4, hw/2-2.4, h_hi-2.4, 5.6);
      }
      // tilt lugs under the chin
      for (s = [-1, 1]) translate([s > 0 ? bw/2+gap : -bw/2-gap-lug_t, 0, 0]) hull() {
        translate([0, h_lo, 0.6]) cube([lug_t, 1.8, hd-0.6]);
        translate([0, hp_u, hp_f]) rotate([0, 90, 0]) oct(8, lug_t);
      }
      // camera pocket
      translate([lens_x, 0, face-e]) {
        linear_extrude(cam_front+cam_pcb-face-0.1) difference() {
          translate([-14.8, h_lo+1]) square([29.6, cam_hi+2.2-h_lo-1]);
          translate([-12.8, cam_lo-0.2]) square([25.6, cam_hi-cam_lo+0.4]);
        }
        for (h = cam_holes) translate(h) cylinder(d = 4.4, h = cam_front-face);
      }
      for (p = head_screws) translate([p[0], p[1], 1]) cylinder(d = 8, h = hd-1);
    }
    for (p = head_screws) translate([p[0], p[1], hd-12]) cylinder(d = m3_thread, h = 13);
    // lens window, a matching second eye, and rings around both
    translate([lens_x, 0, -1]) cylinder(d = 9, h = face+2);
    translate([lens_x, 0, -e]) cylinder(d1 = 11, d2 = 9, h = 1);
    translate([-lens_x, 0, -e]) cylinder(d = 9, h = 1);
    for (s = [-1, 1]) translate([s*lens_x, 0, -e]) difference() { cylinder(d = 16.4, h = 0.6); translate([0, 0, -1]) cylinder(d = 14, h = 3); }
    // LED strip channel + wire hole
    translate([-hw/2+5, 9.2, -e]) cube([hw-10, led_w, 2]);
    translate([40, 9.2, -1]) cube([5, led_w, face+2]);
    // ribbon + LED wire notch in the chin, closed by the cover
    translate([lens_x-10, h_lo-1, cam_front+0.4]) cube([20, 2.4+2.2, hd]);
    for (s = [-1, 1]) translate([s*(bw/2-1), hp_u, hp_f]) rotate([0, s*90, 0]) cylinder(d = m3_clear, h = lug_t+4);
  }
}

module head_cover() {
  difference() {
    union() {
      chamfered(-hw/2, h_lo, hw/2, h_hi, 8, cover_t);
      translate([lens_x, 0, cover_t-e]) for (h = cam_holes) translate(h) cylinder(d = 4.4, h = hd-cam_front-cam_pcb-0.2);
      translate([0, 0, cover_t-e]) linear_extrude(2) for (s = [-1, 1]) // locating tabs
        translate([s*30-8, h_hi-2.4-gap-1.6]) square([16, 1.6]);
    }
    for (p = head_screws) translate([p[0], p[1], -1]) cylinder(d = m3_clear, h = cover_t+2);
  }
}

// ---------------------------------------------------------------- base (top face down)
// Print z = 0 is the top face, X/Y are assembled X/Z.
module frustum(inset, z0) {
  hull() {
    translate([0, 0, z0]) linear_extrude(e) rrect(-top_x+inset, top_back+inset, top_x-inset, top_front-inset, 8-inset);
    translate([0, 0, base_h-e]) linear_extrude(2*e+(inset > 0 ? 1 : 0)) rrect(-foot_x+inset, foot_back+inset, foot_x-inset, foot_front-inset, 16-inset);
  }
}
module base() {
  difference() {
    union() {
      difference() { frustum(0, 0); frustum(bwall, btop); }
      intersection() { // screw posts that grow out of the sloping corners
        frustum(0, 0);
        for (p = plate_screws) translate([p[0], p[1], 0]) cylinder(d = 10, h = base_h-4.3);
      }
    }
    for (p = plate_screws) translate([p[0], p[1], base_h-4.3-12]) cylinder(d = m3_thread, h = 13);
    for (b = base_bolts) translate([b[0], b[1], -1]) cylinder(d = m3_clear, h = btop+2);
    translate([0, 15.5, -1]) linear_extrude(btop+2) rrect(-22, -8, 22, 8, 3);
    translate([-13, foot_back-1, base_h-13]) cube([26, 14, 14]); // cable exit
  }
}

module base_plate() {
  difference() {
    union() {
      chamfered(-foot_x, foot_back, foot_x, foot_front, 16, plate_t);
      for (p = plate_screws) translate([p[0], p[1], 0]) cylinder(d = 10, h = plate_t+4);
    }
    for (p = plate_screws) translate([p[0], p[1], -e]) {
      cylinder(d = 6.6, h = 3.4);
      translate([0, 0, 3.6]) cylinder(d = m3_clear, h = 5); // 0.2 mm skin to bridge on; the screw pokes through
    }
    for (x = [-1, 1]) translate([x*9, foot_back+16, 0]) slot(7, 3, plate_t); // cable tie at the exit
  }
}

// ---------------------------------------------------------------- stand-in electronics
module pi5() translate([pi_x, pi_top, pcb_z]) rotate(-90) { // drawing coordinates
  difference() { cube([pi_l, pi_w, pcb]); for (h = pi_holes) translate([h[0], h[1], -1]) cylinder(d = 2.7, h = 4); }
  translate([0, 0, pcb]) {
    translate([71, 40.3, 0]) cube([17, 13.6, 16]);
    translate([71, 22.2, 0]) cube([17, 13.6, 16]);
    translate([67, 2.3, 0]) cube([21, 16, 13.6]);
    translate([6.7, -1.3, 0]) cube([9, 7.4, 3.2]);
    for (x = [22.5, 36]) translate([x, -1.7, 0]) cube([6.6, 7.9, 3.4]);
    for (x = [47.2, 53.4]) translate([x, 0.7, 0]) cube([3, 15.6, 4.1]);
    translate([7.1, 50, 0]) cube([51, 5, 8.5]);
  }
  translate([-1.7, 22.5, -1.6]) cube([14, 11, 1.5]);
}
module camera3() translate([lens_x, 0, 0]) {
  translate([-12.5, cam_lo, cam_front]) cube([25, cam_hi-cam_lo, cam_pcb]);
  translate([-5.4, -5.4, lens_tip+3.1]) cube([10.8, 10.8, cam_front-lens_tip-3.1]);
  translate([0, 0, lens_tip]) cylinder(d = 5.75, h = 4);
  translate([-9.8, cam_lo, cam_front+cam_pcb]) cube([19.6, 5.71, 2.75]);
}

// ---------------------------------------------------------------- assembly (Z up)
module put_body() translate([0, 0, plate_t+base_h]) rotate([90, 0, 0]) children();
module put_lid() put_body() translate([0, 0, bd+lid_t]) rotate([0, 180, 0]) children();
module put_view() put_body() translate([0, bl+piv_y, piv_z]) rotate([tilt, 0, 0]) translate([0, -hp_u, hp_f]) children();
module put_head() put_view() rotate([0, 180, 0]) children();
module put_cover() put_view() translate([0, 0, -hd-cover_t]) children();
module put_base() translate([0, 0, plate_t+base_h]) rotate([180, 0, 0]) children();

module assembly() {
  color("#2b2350") put_base() base();
  color("#2b2350") mirror([0, 1, 0]) base_plate();
  color("#ffc93c") put_body() body();
  color("#fff3d6") put_lid() lid();
  color("#ffc93c") put_head() head();
  color("#fff3d6") put_cover() head_cover();
  if (show_electronics) { color("green") put_body() pi5(); color("green") put_view() mirror([0, 0, 1]) camera3(); }
}

if (part == "assembly") assembly();
else if (part == "base") base();
else if (part == "base_plate") base_plate();
else if (part == "body") body();
else if (part == "lid") lid();
else if (part == "head") head();
else if (part == "head_cover") head_cover();
// assembled positions, used for interference checks
else if (part == "at_base") put_base() base();
else if (part == "at_base_plate") mirror([0, 1, 0]) base_plate();
else if (part == "at_body") put_body() body();
else if (part == "at_lid") put_lid() lid();
else if (part == "at_head") put_head() head();
else if (part == "at_head_cover") put_cover() head_cover();
else if (part == "at_pi") put_body() pi5();
else if (part == "at_camera") put_view() mirror([0, 0, 1]) camera3();
