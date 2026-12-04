; Reference solution: a ship moved by joystick 0, held inside the picture.
; Imported from racer's reference/input-6a.asm (see tasks/tier4/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - The ship is objects-2c's player: 8 by 8, white, from visible clock
;     ship_x and picture line ship_y, starting at 0 and 0.
;   - Each frame, in overscan, joystick 0 is read once (decision 0024), and
;     the ship moves a clock right if pushed right and ship_x is below 152,
;     a clock left if pushed left and ship_x is above 0, a line down if
;     pushed down and ship_y is below 184, and a line up if pushed up and
;     ship_y is above 0: diagonals move both ways, and pushed against an
;     edge, it stays there.
;
; The kernel is objects-2c's. The input is read in overscan, just before
; the logic that uses it, as late as it can be (decision 0027). With
; VBLANK's write, the read and the moves take 53 cycles at worst, pushed
; right and down, all on line 232.

        processor 6502
        include "vcs.h"

SHIP_X_MAX = 152                ; ship_x: 0..153
SHIP_Y_MAX = 184                ; ship_y: 0..185
WHITE   = $0E

        seg.u vars
        org $80
ShipX   ds 1                    ; visible clock of the player's leftmost pixel
ShipY   ds 1                    ; picture line of the player's first row
ShipPtr ds 2                    ; Ship - ShipY

        seg code
        org $F000

        ; Place object x at visible clock a: on the line after the one in
        ; progress, strobe its RES register and set its HM register for the
        ; HMOVE that follows. The code after it starts the line after that.
        MAC POSITION
        sec
        sta WSYNC
.Divide:
        sbc #15                 ; 2
        bcs .Divide             ; 3, or 2 at the end
        eor #7                  ; 2
        asl                     ; 8
        asl
        asl
        asl
        sta.wx HMP0,x           ; 5
        sta RESP0,x             ; 4: ends at cycle 5k + 18
        sta WSYNC
        ENDM

Reset:
        sei                     ; CPU setup
        cld
        ldx #$FF
        txs
        ; Clear the TIA's write registers, as sweep-1c does.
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
        sta ShipX               ; ship_x = 0
        sta ShipY               ; ship_y = 0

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
        lda #WHITE
        sta COLUP0
        lda #<Ship              ; ShipPtr = Ship - ShipY
        sec
        sbc ShipY
        sta ShipPtr
        lda #>Ship
        sbc #0
        sta ShipPtr+1
        lda ShipX
        ldx #0                  ; player 0
        POSITION                ; line 4
        sta HMOVE               ; line 5: ends at cycle 3
        ldx #34
VBlankLoop:
        sta WSYNC               ; lines 6-39
        dex
        bne VBlankLoop

        ; Picture: lines 40-231. y is the picture line.
        ldy #0
        sta WSYNC               ; line 40
        lda #0
        sta VBLANK
        beq PictureRow          ; always
PictureLoop:
        sta WSYNC               ; lines 41-231
PictureRow:
        lda (ShipPtr),y         ; the player's row, 0 outside it
        sta GRP0
        iny
        cpy #192
        bne PictureLoop

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        ; The joystick, once a frame: bits 7-4 of SWCHA are joystick 0's
        ; right, left, down, and up, each 0 while pushed (RIOT-IO-2),
        ; shifted out into the carry one at a time. Each move takes up to
        ; 15 cycles.
        lda SWCHA               ; 4
        asl                     ; right
        bcs NoRight
        ldx ShipX
        cpx #SHIP_X_MAX
        bcs NoRight             ; at the right edge
        inc ShipX
NoRight:
        asl                     ; left
        bcs NoLeft
        ldx ShipX
        beq NoLeft              ; at the left edge
        dec ShipX
NoLeft:
        asl                     ; down
        bcs NoDown
        ldx ShipY
        cpx #SHIP_Y_MAX
        bcs NoDown              ; at the bottom
        inc ShipY
NoDown:
        asl                     ; up
        bcs NoUp
        ldx ShipY
        beq NoUp                ; at the top
        dec ShipY
NoUp:
        ldx #29
OverscanLoop:
        sta WSYNC               ; lines 233-261
        dex
        bne OverscanLoop

        jmp Frame

        ; The player's rows, with 184 zero rows on each side: enough for a
        ; read on any picture line, wherever in the picture the player is.
        ds 184, 0
Ship:
        .byte %00011000
        .byte %00111100
        .byte %01111110
        .byte %11111111
        .byte %11111111
        .byte %01111110
        .byte %00100100
        .byte %01000010
        ds 184, 0

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
