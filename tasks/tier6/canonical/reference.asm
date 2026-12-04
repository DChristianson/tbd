; Reference solution: a five-note melody, repeating, over a blue screen.
; Imported from racer's reference/audio-4a.asm (see tasks/tier6/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231. Every visible clock shows
;     blue ($84, palette.blue).
;   - Channel 0 plays C4, E4, F4, and A4 for a beat each, C5 for two, then
;     two beats of silence, at 120 beats a minute: 30 frames a beat on NTSC,
;     240 frames in all, repeating forever from the first frame. Each note is
;     the lower square wave, AUDC0 = 12, at the divider nearest its pitch
;     (TIA-AUDIO-3): C4 AUDF0 19 (+2.5 cents), E4 15 (-11.2), F4 14 (+0.5),
;     A4 11 (-13.2), C5 9 (+2.5), all within the sketch's 20 cents. Volume
;     12, and 0 for the rest.
;   - Channel 1 is silent: never written but by startup's clear.
;
; The driver (decision 0023) runs on line 3, right after VSYNC, before any
; other code in the frame, so its writes land on the same line every frame:
; it counts the step's frames down, and when one ends moves to the next and
; writes AUDF0 and AUDV0. A step's sound begins on the frame its first
; write lands in. Its worst case is a new step: 40 cycles, in line 3.
;
; RAM: 2 bytes. ROM: the driver, 29 bytes; the melody, 3 bytes a step for
; 6 steps, 18 bytes.

        processor 6502
        include "vcs.h"

BLUE    = $84
NOTE    = 12                    ; AUDC0: the square wave of period 6
VOLUME  = 12

        seg.u vars
        org $80
Step    ds 1                    ; the step sounding: 0-5
Left    ds 1                    ; its frames left, counting this one

        seg code
        org $F000

Reset:
        sei                     ; CPU setup
        cld
        ldx #$FF
        txs
        ; Clear the TIA's write registers, as sweep-1c does, but WSYNC and
        ; RSYNC.
        lda #0
        sta VSYNC
        sta VBLANK
        ldx #$0F - $04
ClearTIA1:
        sta $04,x               ; NUSIZ0 through PF2
        dex
        bpl ClearTIA1
        ldx #$2C - $15
ClearTIA2:
        sta $15,x               ; AUDC0 through CXCLR
        dex
        bpl ClearTIA2
        lda #NOTE
        sta AUDC0
        ; The driver starts the first step on the first frame.
        lda #STEPS - 1
        sta Step
        lda #1
        sta Left

Frame:
        ; Vertical sync: lines 0-2
        sta WSYNC               ; line 0
        lda #%00000010
        sta VSYNC
        sta WSYNC               ; line 1
        sta WSYNC               ; line 2

        ; Vertical blank: lines 3-39
        sta WSYNC               ; line 3
        lda #0
        sta VSYNC

        ; The driver: 8 cycles holding a step, 41 or 42 starting the next.
        dec Left                ; 5
        bne Hold                ; 2, or 3 taken
        ldx Step                ; 3
        inx                     ; 2
        cpx #STEPS              ; 2
        bne Next                ; 2, or 3 taken
        ldx #0                  ; 2
Next:   stx Step                ; 3
        lda Frames,x            ; 4
        sta Left                ; 3
        lda Dividers,x          ; 4
        sta AUDF0               ; 3
        lda Volumes,x           ; 4
        sta AUDV0               ; 3
Hold:

        lda #BLUE
        sta COLUBK
        ldx #36
VBlankLoop:
        sta WSYNC               ; lines 4-39
        dex
        bne VBlankLoop

        ; Picture: lines 40-231, blue.
        sta WSYNC               ; line 40
        lda #0
        sta VBLANK
        ldx #191
PictureLoop:
        sta WSYNC               ; lines 41-231
        dex
        bne PictureLoop

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        ldx #29
OverscanLoop:
        sta WSYNC               ; lines 233-261
        dex
        bne OverscanLoop
        jmp Frame

        ; The melody: C4, E4, F4, A4 a beat each, C5 two, two beats' rest.
STEPS = 6
Frames:
        .byte 30, 30, 30, 30, 60, 60
Dividers:
        .byte 19, 15, 14, 11, 9, 9
Volumes:
        .byte VOLUME, VOLUME, VOLUME, VOLUME, VOLUME, 0

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
