; Reference solution: two ships, each moved by its own joystick and held
; inside the picture.
; Imported from racer's reference/input-7a.asm (see tasks/tier4/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - The ship is player 0: 8 by 8, white, moved by joystick 0, from visible
;     clock Ship0X and picture line Ship0Y, starting at 0 and 0.
;   - The foe is player 1: the same shape, yellow, moved by joystick 1, from
;     visible clock Ship1X and picture line Ship1Y, starting at 100 and 100.
;   - Each frame, in overscan, SWCHA is read once for both joysticks
;     (decision 0024), and each player moves a clock right if pushed right
;     and its X is below 152, a clock left if pushed left and its X is above
;     0, a line down if pushed down and its Y is below 184, and a line up if
;     pushed up and its Y is above 0: diagonals move both ways, and pushed
;     against an edge, it stays there.
;
; The input is read in overscan, just before the logic that uses it, as late
; as it can be (decision 0027). With the writes to VBLANK and TIM64T, the
; read and the moves take 99 cycles at worst, both joysticks pushed right
; and down, so they run from line 232 into line 233. The timer ends the
; overscan, so the moves do not change the frame's length.

        processor 6502
        include "vcs.h"

SHIP_X_MAX = 152                ; 0..153
SHIP_Y_MAX = 184                ; 0..185
WHITE   = $0E
YELLOW  = $1E

        seg.u vars
        org $80

Ship0X    ds 1                    ; visible clock of the player's leftmost pixel
Ship0Y    ds 1                    ; picture line of the player's first row
Ship1X    ds 1                    ; visible clock of the foe's leftmost pixel
Ship1Y    ds 1                    ; picture line of the foe's first row
Ship0Ptr  ds 2                    ; Ship - Ship0Y
Ship1Ptr  ds 2                    ; Ship - Ship1Y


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
        sta Ship0X               ; ship_x = 0
        sta Ship0Y               ; ship_y = 0
        lda #100
        sta Ship1X
        sta Ship1Y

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
        lda #YELLOW
        sta COLUP1
        lda #<Ship              ; Ship0Ptr = Ship - Ship0Y
        sec
        sbc Ship0Y
        sta Ship0Ptr
        lda #>Ship
        sbc #0
        sta Ship0Ptr+1
        lda Ship0X
        ldx #0                  ; player 0
        POSITION                ; line 4
        lda #<Ship             ; Ship1Ptr = Ship - Ship1Y
        sec
        sbc Ship1Y
        sta Ship1Ptr
        lda #>Ship
        sbc #0
        sta Ship1Ptr+1
        lda Ship1X
        ldx #1                  ; player 1
        POSITION                ; line 6
        sta HMOVE               ; line 7: ends at cycle 3
        ldx #32
VBlankLoop:
        sta WSYNC               ; lines 8-39
        dex
        bne VBlankLoop

        ; Picture: lines 40-231. y is the picture line.
        ldy #0
        lda (Ship1Ptr),y         ; the foe's row, 0 outside it
        tax
        sta WSYNC               ; line 40
        lda #0
        sta VBLANK
        beq PictureRow          ; always
PictureLoop:
        lda (Ship1Ptr),y         ; the foe's row, 0 outside it
        tax
        sta WSYNC               ; lines 41-231
PictureRow:
        lda (Ship0Ptr),y         ; the player's row, 0 outside it
        sta GRP0
        stx GRP1
        iny
        cpy #192
        bne PictureLoop

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK

        ; set timer
        lda #$21
        sta TIM64T

        ; The joysticks, once a frame: 
        ; bits 7-4 of SWCHA are joystick 0's and bits 3-0 of SWCHA are joystick 1's
        ; in the order right, left, down, and up, each 0 while pushed (RIOT-IO-2),
        ; shifted out into the carry one at a time.
        lda SWCHA               ; 4
        asl                     ; right
        bcs NoRight
        ldx Ship0X
        cpx #SHIP_X_MAX
        bcs NoRight             ; at the right edge
        inc Ship0X
NoRight:
        asl                     ; left
        bcs NoLeft
        ldx Ship0X
        beq NoLeft              ; at the left edge
        dec Ship0X
NoLeft:
        asl                     ; down
        bcs NoDown
        ldx Ship0Y
        cpx #SHIP_Y_MAX
        bcs NoDown              ; at the bottom
        inc Ship0Y
NoDown:
        asl                     ; up
        bcs NoUp
        ldx Ship0Y
        beq NoUp                ; at the top
        dec Ship0Y
NoUp:
        asl                     ; right
        bcs NoRight1
        ldx Ship1X
        cpx #SHIP_X_MAX
        bcs NoRight1             ; at the right edge
        inc Ship1X
NoRight1:
        asl                     ; left
        bcs NoLeft1
        ldx Ship1X
        beq NoLeft1              ; at the left edge
        dec Ship1X
NoLeft1:
        asl                     ; down
        bcs NoDown1
        ldx Ship1Y
        cpx #SHIP_Y_MAX
        bcs NoDown1              ; at the bottom
        inc Ship1Y
NoDown1:
        asl                     ; up
        bcs NoUp1
        ldx Ship1Y
        beq NoUp1                ; at the top
        dec Ship1Y
NoUp1:


OverscanLoop:
        lda INTIM
        bpl OverscanLoop
        sta WSYNC     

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
