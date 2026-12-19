; KidPrint "get ready" job for the Original Prusa MINI/MINI+
; Homes, then parks the head and bed in the SAME pose every kid print ends in,
; so the camera always sees the bed from the same place.
; Keep these park moves identical to the "KidPrint park" lines you add to the
; End G-code of your KidPrint printer profile in PrusaSlicer (see README).
; printer_model = MINI
M862.3 P "MINI" ; printer model check
G90 ; absolute positioning
G28 ; home all axes
G1 Z150 F720 ; KidPrint park: lift head out of the camera's view
G1 X178 Y178 F4200 ; KidPrint park: head to the side, bed to the park position
M84 E ; keep X/Y motors holding so the bed doesn't slide while the plate is handled
; (the firmware's idle timeout releases them later)
