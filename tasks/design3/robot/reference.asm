; Reference for the full-game task's check. It is not a game: the check asks
; only for a stable frame, and this is the smallest program that shows what
; passes. It draws a road, green verges and a block in each half of the
; screen that moves down the road.
;
;   lines   0-2    VSYNC
;   lines   3-39   vertical blank
;   lines  40-231  picture: verge, road with the block, verge
;   lines 232-261  overscan, blanked

    processor 6502
NO_ILLEGAL_OPCODES = 1
    include "vcs.h"
    include "macro.h"

    SEG.U VARS
    ORG $80
BlockLine   ds 1            ; first road line the block is drawn on

    SEG CODE
    ORG $F000

Reset:
    CLEAN_START
    lda #$1E
    sta COLUPF              ; the block is yellow
    lda #$10
    sta PF1                 ; one playfield bit, repeated in the right half

NewFrame:
    VERTICAL_SYNC

    ldx #37
VBlankLoop:
    sta WSYNC
    dex
    bne VBlankLoop
    stx VBLANK

    lda #$C4                ; green verge
    sta COLUBK
    ldx #32
TopVerge:
    sta WSYNC
    dex
    bne TopVerge

    lda #$04                ; grey road, 128 lines
    sta COLUBK
    ldx #0
Road:
    sta WSYNC
    txa
    sec
    sbc BlockLine
    cmp #8                  ; carry clear on the block's 8 lines
    lda #$10
    bcc ShowBlock
    lda #0
ShowBlock:
    sta PF1
    inx
    cpx #128
    bne Road

    lda #$C4
    sta COLUBK
    lda #0
    sta PF1
    ldx #32
BottomVerge:
    sta WSYNC
    dex
    bne BottomVerge

    lda #2
    sta VBLANK

    inc BlockLine           ; the block moves down a line a frame
    lda BlockLine
    cmp #120
    bcc Keep
    lda #0
    sta BlockLine
Keep:

    ldx #29
Overscan:
    sta WSYNC
    dex
    bne Overscan
    jmp NewFrame

    ORG $FFFA
    .word Reset
    .word Reset
    .word Reset
