; Reference solution: a ship moving down and right, in front of the
; gate picture.
; Imported from racer's reference/objects-3a-player.asm (see tasks/tier3/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - The picture is playfield-3a's gate, orange ($3C) on blue ($84), with
;     the ship, white ($0E), 2G's image, in front of it: on the main loop's
;     frame f (counting from 0), at visible clock f mod 153 and picture line
;     f mod 185, as objects-2c's player. Where the ship's cells are
;     transparent, the gate shows.
;   - On every picture line after the first, PF0, PF1, and PF2 are each
;     written once, in playfield-3a's windows (TIA-PF-5), and GRP0 before
;     color clock 68.
;
; This is playfield-3a's kernel with objects-2d's player in it. The player
; is placed in vertical blank; each line's row is read on the line before
; and written first, at cycle 3, then the line's three playfield registers
; from the row's tables, at cycles 10, 17, and 24 (clocks 30, 51, and 72),
; each before its first pixel on the left. A player is in front of the
; playfield (TIA-OBJ-6), which is the program's order. The playfield row
; is X, stepped on every 16th line; Y is the picture line.
;
; Line 40 only turns VBLANK off: its rows were written in vertical blank,
; as in playfield-3a. A line takes 47 cycles with its WSYNC, 48 at the
; start of a row, and one more where the row's read crosses a page: at
; most 49, so 27 are left.

        processor 6502
        include "vcs.h"

SHIP_X_RANGE = 153              ; ship_x: 0..153
SHIP_Y_RANGE = 185              ; ship_y: 0..185
ROW_LINES = 16                  ; the gate's cell height
WHITE   = $0E                   ; palette.white, NTSC
ORANGE  = $3C                   ; palette.orange
BLUE    = $84                   ; palette.blue

        seg.u vars
        org $80
ShipX   ds 1                    ; visible clock of the player's leftmost pixel
ShipY   ds 1                    ; picture line of the player's first row
ShipPtr ds 2                    ; Ship - ShipY

        seg code
        org $F000

        ; Place object x at visible clock a, as in objects-2c.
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

        ; v = (v + step) % range, for v already in 0..range.
        MAC STEP
        lda {1}
        clc
        adc #{2}
        cmp #{3}
        bcc .Store
        sbc #{3}
.Store:
        sta {1}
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
        ldx #$29 - $15
ClearTIA2:
        sta $15,x               ; AUDC0 through RESMP1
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

        ; Vertical blank: lines 3-39. CTRLPF = 1, the colors, the player's
        ; pointer and position, and the picture's first row.
        sta WSYNC               ; line 3
        lda #0
        sta VSYNC
        lda #1
        sta CTRLPF
        lda #ORANGE
        sta COLUPF
        lda #BLUE
        sta COLUBK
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
        lda RowPF0              ; picture line 0's playfield
        sta PF0
        lda RowPF1
        sta PF1
        lda RowPF2
        sta PF2
        ldx #34
VBlankLoop:
        sta WSYNC               ; lines 6-39
        dex
        bne VBlankLoop
        ldy #0                  ; picture line 0's row, in line 39
        lda (ShipPtr),y
        sta GRP0
        iny                     ; and line 1's
        lda (ShipPtr),y
        ldx #0                  ; the playfield row

        ; Picture: lines 40-231. y is the picture line.
        sta WSYNC               ; line 40
        stx VBLANK              ; x = 0
Line:
        sta WSYNC               ; lines 41-231
        sta GRP0                ;  3: clock 9
        lda RowPF0,x            ;  7
        sta PF0                 ; 10: clock 30
        lda RowPF1,x            ; 14
        sta PF1                 ; 17: clock 51
        lda RowPF2,x            ; 21
        sta PF2                 ; 24: clock 72
        iny
        tya                     ; the next line starts a row: the next row
        and #ROW_LINES - 1
        bne SameRow
        inx
SameRow:
        lda (ShipPtr),y         ; the next line's row, 0 outside it
        cpy #192
        bne Line

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        STEP ShipX, 1, SHIP_X_RANGE
        STEP ShipY, 1, SHIP_Y_RANGE
        ldx #29
OverscanLoop:
        sta WSYNC               ; lines 233-261
        dex
        bne OverscanLoop

        jmp Frame

        ; The player's rows, with 184 zero rows on each side, and one more
        ; after, as in objects-2d.
        ds 184, 0
Ship:
        .byte %00011000         ; ...##...
        .byte %00111100         ; ..####..
        .byte %01111110         ; .######.
        .byte %11111111         ; ########
        .byte %11111111         ; ########
        .byte %01111110         ; .######.
        .byte %00100100         ; ..#..#..
        .byte %01000010         ; .#....#.
        ds 185, 0

        ; playfield-3a's tables, which share one page, so no indexed read
        ; crosses one.
        ALIGN 256
RowPF0:
        .byte $F0,$10,$D0,$D0,$D0,$D0,$D0,$D0,$D0,$10,$10,$F0
RowPF1:
        .byte $FF,$00,$C0,$C0,$C0,$C0,$C0,$C0,$C0,$00,$00,$FF
RowPF2:
        .byte $FF,$00,$FF,$01,$FD,$05,$05,$05,$05,$00,$00,$FF

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
