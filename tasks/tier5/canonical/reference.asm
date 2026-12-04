; Reference solution: a ship moved by joystick 0 through a maze whose walls
; stop it before it enters one.
; Imported from racer's reference/game-7b.asm (see tasks/tier5/NOTICE.md),
; with LOOKUP set to 1 at the top of the code. The comments below are
; racer's, and use racer's names for its files and documents. Racer
; assembles the file twice:
;
;   LOOKUP = 0 (game-7b-latch): as the compiler builds 7B. In overscan, bit
;     7 of CXP0FB says whether the ship met the walls in the picture just
;     drawn; if it did, the ship goes back to the last position at which it
;     did not, and then the joystick moves it. Held against a wall, it is
;     put back and moved in again every frame, so it is drawn one clock or
;     line inside the wall for as long as it is held.
;   LOOKUP = 1 (game-7b-lookup): each move is tested before it is made. The
;     ship's solid cells at the new position are looked up in a table of
;     the maze's walls, and it moves only if none is a wall, so it is never
;     drawn inside one. This is `meets(ship, maze, x: ..., y: ...)` in an
;     `if`, with the move in its `else`.
;
; Expected behavior, both:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - The maze is the playfield, 40 cells of 4 clocks by 12 rows of 16
;     lines, walls in blue ($84) on black, each row's left and right halves
;     written on every line (asymmetric, TIA-PF-1).
;   - The ship is player 0: 8 by 8, white, from visible clock ShipX and
;     picture line ShipY, starting at 20 and 20. A clock left, right, or a
;     line up or down for each direction of joystick 0 held, within 0..152
;     and 0..184, read once a frame in overscan, in the order left, right,
;     up, down, as 7B's statements are.
;
; Kernel, lines 41-231, in cycles from the end of WSYNC: GRP0 by 8; the left
; half's PF0, PF1, PF2 by 15, 22, 29; the right half's by 36, 43, 50, each
; after the left half's pixels of that register are drawn (clocks 84, 116,
; 148) and before the right half's begin; then the row, every 16 lines; 65
; at most. Line 40 is row 0, a wall across the whole picture, so its halves
; are the same and it is written before the loop, with VBLANK.

        processor 6502
        include "vcs.h"

        IFNCONST LOOKUP
LOOKUP  = 1
        ENDIF

SHIP_X_MAX = 152                ; 0..153
SHIP_Y_MAX = 184                ; 0..185
WHITE   = $0E
BLUE    = $84

        seg.u vars
        org $80

ShipX     ds 1                  ; visible clock of the ship's leftmost pixel
ShipY     ds 1                  ; picture line of the ship's first row
ShipPtr   ds 2                  ; Ship - ShipY
        IF LOOKUP = 0
LastX     ds 1                  ; the last position at which it met nothing
LastY     ds 1
        ELSE
TestX     ds 1                  ; the position Meets tests
TestY     ds 1
Cell      ds 1                  ; TestX / 4: the maze column of its first clock
Shift     ds 1                  ; TestX mod 4
Row       ds 1                  ; the maze row Band tests
Lower     ds 1                  ; the ship's rows in the row below
Hi        ds 1                  ; a band's clocks, shifted to its cells
Lo        ds 1
Bit       ds 1                  ; RowBit of Row
ColPtr    ds 2                  ; ColLo or ColHi, by Row
        ENDIF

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
        ; Clear the TIA's write registers, as sweep-1c does; CXCLR among them,
        ; so no latch is left from power-on.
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
        lda #20
        sta ShipX
        sta ShipY
        IF LOOKUP = 0
        sta LastX
        sta LastY
        ENDIF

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
        lda #BLUE
        sta COLUPF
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

        ; Picture: lines 40-231. Y is the picture line, X the maze row.
        ldy #0
        lda (ShipPtr),y         ; line 0's ship row
        tax
        sta WSYNC               ; line 40
        lda #0                  ; 2
        sta VBLANK              ; 3   5
        stx GRP0                ; 3   8
        lda #$F0                ; 2  10   row 0: a wall across both halves
        sta PF0                 ; 3  13
        lda #$FF                ; 2  15
        sta PF1                 ; 3  18
        sta PF2                 ; 3  21
        ldx #0                  ; 2  23
        iny                     ; 2  25
PictureLoop:
        sta WSYNC               ; lines 41-231
        lda (ShipPtr),y         ; 5   5 (+1 across a page)
        sta GRP0                ; 3   8
        lda PF0L,x              ; 4  12
        sta PF0                 ; 3  15
        lda PF1L,x              ; 4  19
        sta PF1                 ; 3  22
        lda PF2L,x              ; 4  26
        sta PF2                 ; 3  29
        lda PF0R,x              ; 4  33
        sta PF0                 ; 3  36
        lda PF1R,x              ; 4  40
        sta PF1                 ; 3  43
        lda PF2R,x              ; 4  47
        sta PF2                 ; 3  50
        iny                     ; 2  52
        tya                     ; 2  54
        and #15                 ; 2  56
        bne SameRow             ; 3  59, or 2
        inx                     ; 2  60: the next maze row
SameRow:
        cpy #192                ; 2  62
        bne PictureLoop         ; 3  65

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        lda #33                 ; as input-7a: the frame ends on line 261
        sta TIM64T

        IF LOOKUP = 0
        ; meets(ship, maze), by the latch: the ship drew over a wall in the
        ; picture just drawn.
        lda CXP0FB              ; bit 7: player 0 and the playfield
        sta CXCLR
        bpl NoHit
        lda LastX               ; met: back to where it met nothing
        sta ShipX
        lda LastY
        sta ShipY
        jmp Move
NoHit:
        lda ShipX
        sta LastX
        lda ShipY
        sta LastY
Move:
        ; The joystick: bits 7-4 of SWCHA, right, left, down, up, each 0
        ; while pushed (RIOT-IO-2).
        lda SWCHA
        and #%01000000          ; left
        bne NoLeft
        lda ShipX
        beq NoLeft
        dec ShipX
NoLeft:
        lda SWCHA
        and #%10000000          ; right
        bne NoRight
        lda ShipX
        cmp #SHIP_X_MAX
        bcs NoRight
        inc ShipX
NoRight:
        lda SWCHA
        and #%00010000          ; up
        bne NoUp
        lda ShipY
        beq NoUp
        dec ShipY
NoUp:
        lda SWCHA
        and #%00100000          ; down
        bne NoDown
        lda ShipY
        cmp #SHIP_Y_MAX
        bcs NoDown
        inc ShipY
NoDown:

        ELSE
        ; Each move tested before it is made: meets(ship, maze, x: ..., y:
        ; ...) at the new position, and the move only if it is false.
        lda SWCHA
        and #%01000000          ; left
        bne NoLeft
        ldx ShipX
        beq NoLeft
        dex
        stx TestX
        lda ShipY
        sta TestY
        jsr Meets
        bcs NoLeft
        dec ShipX
NoLeft:
        lda SWCHA
        and #%10000000          ; right
        bne NoRight
        ldx ShipX
        cpx #SHIP_X_MAX
        bcs NoRight
        inx
        stx TestX
        lda ShipY
        sta TestY
        jsr Meets
        bcs NoRight
        inc ShipX
NoRight:
        lda SWCHA
        and #%00010000          ; up
        bne NoUp
        ldy ShipY
        beq NoUp
        dey
        sty TestY
        lda ShipX
        sta TestX
        jsr Meets
        bcs NoUp
        dec ShipY
NoUp:
        lda SWCHA
        and #%00100000          ; down
        bne NoDown
        ldy ShipY
        cpy #SHIP_Y_MAX
        bcs NoDown
        iny
        sty TestY
        lda ShipX
        sta TestX
        jsr Meets
        bcs NoDown
        inc ShipY
NoDown:
        ENDIF

OverscanLoop:
        lda INTIM
        bpl OverscanLoop
        sta WSYNC
        jmp Frame

        IF LOOKUP = 1
        ; Whether the ship's solid cells at (TestX, TestY) cover a wall: the
        ; carry, set if they do. The ship is 8 lines and a maze row 16, so
        ; it covers at most two rows: its rows above the boundary, from
        ; BandTop, in row TestY / 16, and the rest, from BandBot, in the row
        ; below. Each is a mask of the 8 clocks the ship covers in that row.
Meets:
        lda TestX
        lsr
        lsr
        sta Cell
        lda TestX
        and #3
        sta Shift
        lda TestY
        lsr
        lsr
        lsr
        lsr
        sta Row
        lda TestY
        and #15
        tax
        lda BandBot,x
        sta Lower
        lda BandTop,x
        jsr Band
        bcs MeetsDone
        lda Lower
        beq MeetsDone           ; the carry is clear: nothing below
        inc Row
        jsr Band
MeetsDone:
        rts

        ; Whether a mask of the ship's clocks, in A, covers a wall in Row:
        ; the carry. The mask shifted right by Shift puts its clocks in
        ; three cells from Cell: Hi's high and low nibbles, then Lo's high.
        ; 8 clocks, from at most 3 past a cell's start, end in the third.
Band:
        sta Hi
        lda #0
        sta Lo
        ldy Shift
        beq Shifted
ShiftLoop:
        lsr Hi
        ror Lo
        dey
        bne ShiftLoop
Shifted:
        ldx Row
        lda RowBit,x
        sta Bit
        lda #<ColLo
        ldy #>ColLo
        cpx #8
        bcc RowsLo
        lda #<ColHi
        ldy #>ColHi
RowsLo:
        sta ColPtr
        sty ColPtr+1
        ldy Cell
        lda Hi
        and #$F0
        beq NotFirst
        lda (ColPtr),y
        and Bit
        bne Wall
NotFirst:
        iny
        lda Hi
        and #$0F
        beq NotSecond
        lda (ColPtr),y
        and Bit
        bne Wall
NotSecond:
        iny
        lda Lo
        and #$F0
        beq Clear
        lda (ColPtr),y
        and Bit
        bne Wall
Clear:
        clc
        rts
Wall:
        sec
        rts
        ENDIF

        ; The tables, generated from examples/7b-maze.racer's field and the
        ; ship's rows.
        align 256
        ; The maze's rows as playfield bytes, row 0 first: each half's PF0,
        ; PF1, and PF2 (TIA-PF-1), the right half written mid-line.
PF0L      .byte $F0, $10, $10, $10, $10, $10, $10, $10, $10, $10, $10, $F0
PF1L      .byte $FF, $02, $02, $00, $00, $02, $02, $02, $02, $02, $02, $FF
PF2L      .byte $FF, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $FF
PF0R      .byte $F0, $10, $10, $10, $10, $10, $10, $00, $00, $10, $10, $F0
PF1R      .byte $FF, $02, $02, $00, $00, $02, $02, $02, $02, $02, $02, $FF
PF2R      .byte $FF, $80, $80, $80, $80, $80, $80, $80, $80, $80, $80, $FF

        ; The maze's walls by column, for the lookup: bit r of ColLo[c] is
        ; cell (c, r) for rows 0-7, and of ColHi[c] for rows 8-11.
ColLo     .byte $FF, $01, $01, $01, $01, $01, $01, $01, $01, $01   ; columns 0-9
          .byte $E7, $01, $01, $01, $01, $01, $01, $01, $01, $01   ; columns 10-19
          .byte $7F, $01, $01, $01, $01, $01, $01, $01, $01, $01   ; columns 20-29
          .byte $E7, $01, $01, $01, $01, $01, $01, $01, $01, $FF   ; columns 30-39
ColHi     .byte $0F, $08, $08, $08, $08, $08, $08, $08, $08, $08   ; columns 0-9
          .byte $0F, $08, $08, $08, $08, $08, $08, $08, $08, $08   ; columns 10-19
          .byte $0E, $08, $08, $08, $08, $08, $08, $08, $08, $08   ; columns 20-29
          .byte $0F, $08, $08, $08, $08, $08, $08, $08, $08, $0F   ; columns 30-39
RowBit    .byte $01, $02, $04, $08, $10, $20, $40, $80, $01, $02, $04, $08   ; the bit of row r

        ; The ship's rows OR'd over each maze row it covers, by its top line
        ; mod 16: rows above line 16 into BandTop, the rest into BandBot.
BandTop   .byte $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $FF, $7E, $3C, $18
BandBot   .byte $00, $00, $00, $00, $00, $00, $00, $00, $00, $42, $66, $7E, $FF, $FF, $FF, $FF

        ; The ship's rows, with 184 zero rows on each side: enough for a
        ; read on any picture line, wherever in the picture it is.
        align 256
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
