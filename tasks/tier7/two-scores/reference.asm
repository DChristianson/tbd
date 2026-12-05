; Reference solution: two players' scores, 7 in white on the left and 13 in
; yellow on the right, in a font of digits 3 cells wide and 5 tall, near the
; top of a black screen, with a tens digit of 0 left blank.
; Adapted from the score display in racer's reference/game-6c.asm (see
; tasks/tier7/NOTICE.md): its frame, its ScoreSetup, its score kernel and
; its font tables are game-6c's, with the scores fixed and the rest of the
; game left out. The comments use racer's names for its files and
; target-model facts.
;
; Expected behavior (checked by check.toml):
;   - Every frame after the first is 262 lines, VSYNC is on for frame lines
;     0-2, and output is blanked outside frame lines 40-231.
;   - Picture lines 4-23 show the left score in playfield pixels 8-10
;     (tens, blank) and 12-14 (ones) in white, and the right score in
;     pixels 25-27 and 29-31 in yellow, each glyph row 4 lines tall; every
;     other clock of the picture is black.
;
; Vertical blank builds the scores' rows in RAM, as game-6c's ScoreSetup
; does: each score's tens and ones are offsets into the font tables, and a
; tens of 0 is offset 50, a blank glyph. The kernel is game-6c's score
; kernel: the left half's PF1 and PF2 written in horizontal blank, the right
; half's PF1 at visible clock 43 and PF2 at 76, in their windows
; (TIA-PF-5), and the playfield in score mode (TIA-PF-6), so that the left
; half is drawn in COLUP0 and the right in COLUP1.

        processor 6502
        include "vcs.h"
NO_ILLEGAL_OPCODES = 1          ; SLEEP pads odd cycles with `bit VSYNC`
        include "macro.h"

SCORE_MODE = $02                ; CTRLPF: the playfield in COLUP0 and COLUP1
WHITE   = $0E
YELLOW  = $1E
LEFT_SCORE = 7
RIGHT_SCORE = 13
VBLANK_TIMER = 43               ; INTIM reads 0 during line 38
OVERSCAN_TIMER = 35             ; INTIM reads 0 during line 260

        seg.u vars
        org $80
Score   ds 2                    ; left, right: 0..21
TL      ds 1                    ; the scores' glyph offsets
OL      ds 1
TR      ds 1
OR      ds 1
Tmp     ds 1
ScoreL1 ds 5                    ; each score row: the left half's PF1
ScoreL2 ds 5                    ; its PF2
ScoreR1 ds 5                    ; the right half's PF1

        seg code
        org $F000

Reset:
        sei
        cld
        ldx #$FF
        txs
        ; Clear the TIA's write registers, but WSYNC and RSYNC, and RAM.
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
        ldx #$7F
ClearRAM:
        sta $80,x
        dex
        bpl ClearRAM
        lda #LEFT_SCORE
        sta Score
        lda #RIGHT_SCORE
        sta Score+1

Frame:
        ; Vertical sync: lines 0-2
        sta WSYNC               ; line 0
        lda #%00000010
        sta VSYNC
        sta WSYNC               ; line 1
        sta WSYNC               ; line 2

        ; Vertical blank: lines 3-39, ended by the timer. A black
        ; background, and each side's color.
        sta WSYNC               ; line 3
        lda #0
        sta VSYNC
        lda #VBLANK_TIMER
        sta TIM64T
        lda #0
        sta COLUBK
        sta PF0
        sta PF1
        sta PF2
        lda #WHITE
        sta COLUP0
        lda #YELLOW
        sta COLUP1

        ; The scores' rows, as game-6c's ScoreSetup.
ScoreSetup:
        lda #SCORE_MODE
        sta CTRLPF
        ldx Score
        lda TensOffset,x
        sta TL
        lda OnesOffset,x
        sta OL
        ldx Score+1
        lda TensOffset,x
        sta TR
        lda OnesOffset,x
        sta OR
        ldy #4
ScoreRows:
        tya
        clc
        adc TL
        tax
        lda GlyphTensL,x
        sta ScoreL1,y
        tya
        clc
        adc OL
        tax
        lda GlyphOnesL,x
        sta ScoreL2,y
        tya
        clc
        adc TR
        tax
        lda GlyphTensR,x
        sta Tmp
        tya
        clc
        adc OR
        tax
        lda GlyphOnesR,x
        ora Tmp
        sta ScoreR1,y
        dey
        bpl ScoreRows

WaitVBlank:
        lda INTIM
        bne WaitVBlank
        sta WSYNC               ; line 39

        ; Picture: lines 40-231. Lines 0-3 are black.
        sta WSYNC               ; line 40
        lda #0
        sta VBLANK
        ldx #3
Blank0: sta WSYNC               ; lines 41-43
        dex
        bne Blank0
        ldx #0                  ; row
        ldy #4                  ; lines left in the row
        jmp Scores

        ; The kernel starts a page, so that no branch in it crosses one, as
        ; game-6c's zones do.
        ALIGN 256
Scores:
        sta WSYNC               ; picture lines 4-23
        lda ScoreL1,x           ;  4
        sta PF1                 ;  7
        lda ScoreL2,x           ; 11
        sta PF2                 ; 14
        lda ScoreR1,x           ; 18
        SLEEP 16                ; 34
        sta PF1                 ; 37: visible 43
        lda #0                  ; 39
        SLEEP 6                 ; 45
        sta PF2                 ; 48: visible 76
        dey
        bne ScoresSame
        inx
        ldy #4
ScoresSame:
        cpx #5
        bne Scores

        sta WSYNC               ; picture line 24
        lda #0
        sta PF0
        sta PF1
        sta PF2
        ldx #167
Nothing:
        sta WSYNC               ; picture lines 25-191
        dex
        bne Nothing

        ; Overscan: lines 232-261, ended by the timer.
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        lda #OVERSCAN_TIMER
        sta TIM64T
WaitOverscan:
        lda INTIM
        bne WaitOverscan
        sta WSYNC               ; line 261
        jmp Frame

        ALIGN 256
; game-6c's font tables.
; Each digit's 5 rows, 3 cells each, as the registers want them: the left
; score's tens in PF1's bits 3-1 (pixels 8-10), its ones in PF2's bits 0-2
; (pixels 12-14, PF2 drawn bit 0 first); the right score's tens in PF1's
; bits 6-4 (pixels 25-27) and ones in bits 2-0 (29-31). A tens digit at
; offset 50 is blank, for a score below 10.
GlyphTensL:
        .byte $0E, $0A, $0A, $0A, $0E, $04, $0C, $04, $04, $0E, $0E, $02, $0E, $08, $0E, $0E
        .byte $02, $0E, $02, $0E, $0A, $0A, $0E, $02, $02, $0E, $08, $0E, $02, $0E, $0E, $08
        .byte $0E, $0A, $0E, $0E, $02, $02, $02, $02, $0E, $0A, $0E, $0A, $0E, $0E, $0A, $0E
        .byte $02, $0E, $00, $00, $00, $00, $00
GlyphOnesL:
        .byte $07, $05, $05, $05, $07, $02, $03, $02, $02, $07, $07, $04, $07, $01, $07, $07
        .byte $04, $07, $04, $07, $05, $05, $07, $04, $04, $07, $01, $07, $04, $07, $07, $01
        .byte $07, $05, $07, $07, $04, $04, $04, $04, $07, $05, $07, $05, $07, $07, $05, $07
        .byte $04, $07
GlyphTensR:
        .byte $70, $50, $50, $50, $70, $20, $60, $20, $20, $70, $70, $10, $70, $40, $70, $70
        .byte $10, $70, $10, $70, $50, $50, $70, $10, $10, $70, $40, $70, $10, $70, $70, $40
        .byte $70, $50, $70, $70, $10, $10, $10, $10, $70, $50, $70, $50, $70, $70, $50, $70
        .byte $10, $70, $00, $00, $00, $00, $00
GlyphOnesR:
        .byte $07, $05, $05, $05, $07, $02, $06, $02, $02, $07, $07, $01, $07, $04, $07, $07
        .byte $01, $07, $01, $07, $05, $05, $07, $01, $01, $07, $04, $07, $01, $07, $07, $04
        .byte $07, $05, $07, $07, $01, $01, $01, $01, $07, $05, $07, $05, $07, $07, $05, $07
        .byte $01, $07
; Each score's offsets into them, for scores 0-21.
TensOffset:
        .byte $32, $32, $32, $32, $32, $32, $32, $32, $32, $32
        .byte $05, $05, $05, $05, $05, $05, $05, $05, $05, $05
        .byte $0A, $0A
OnesOffset:
        .byte $00, $05, $0A, $0F, $14, $19, $1E, $23, $28, $2D
        .byte $00, $05, $0A, $0F, $14, $19, $1E, $23, $28, $2D
        .byte $00, $05

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
