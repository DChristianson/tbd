; Reference solution: a two-digit number that counts frames, 00 to 99 and
; round again, in a font of digits 3 cells wide and 5 tall, near the top
; left of a black screen.
; Adapted from the score display in racer's reference/game-6c.asm (see
; tasks/tier7/NOTICE.md): its frame, its score kernel, and its way of
; building each frame's score rows from font tables in vertical blank, with
; one number counted in decimal instead of two scores. The comments use
; racer's names for its files and target-model facts.
;
; Expected behavior (checked by check.toml):
;   - Every frame after the first is 262 lines, VSYNC is on for frame lines
;     0-2, and output is blanked outside frame lines 40-231.
;   - On frame f, counted from 0, picture lines 4-23 show f mod 100 as two
;     digits, the tens in playfield pixels 8-10 and the ones in pixels
;     12-14, each glyph row 4 lines tall, in white; every other clock of the
;     picture is black.
;
; The count is kept in binary-coded decimal, one digit a nibble, so that
; adding 1 in decimal mode carries from 9 to the tens and wraps from 99 to
; 00. It is added to in overscan, after the frame that shows it, so the
; first frame shows 00. Vertical blank looks up each digit's 5 rows, as
; game-6c's ScoreSetup does, and stores them in RAM for the kernel: the
; tens for PF1 (bits 3-1, pixels 8-10), the ones for PF2 (bits 0-2,
; pixels 12-14, PF2 drawn bit 0 first). The kernel is game-6c's score
; kernel, with the right half's PF1 and PF2 cleared in their windows
; (TIA-PF-5), at visible clocks 43 and 76.

        processor 6502
        include "vcs.h"
NO_ILLEGAL_OPCODES = 1          ; SLEEP pads odd cycles with `bit VSYNC`
        include "macro.h"

WHITE   = $0E
VBLANK_TIMER = 43               ; INTIM reads 0 during line 38
OVERSCAN_TIMER = 35             ; INTIM reads 0 during line 260

        seg.u vars
        org $80
Count   ds 1                    ; the number shown, in BCD: $00-$99
Tens    ds 1                    ; each digit's offset into the font tables
Ones    ds 1
RowsPF1 ds 5                    ; each glyph row: the tens, for PF1
RowsPF2 ds 5                    ; the ones, for PF2

        seg code
        org $F000

Reset:
        sei
        cld
        ldx #$FF
        txs
        ; Clear the TIA's write registers, but WSYNC and RSYNC, and RAM:
        ; the count starts at 0.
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

Frame:
        ; Vertical sync: lines 0-2
        sta WSYNC               ; line 0
        lda #%00000010
        sta VSYNC
        sta WSYNC               ; line 1
        sta WSYNC               ; line 2

        ; Vertical blank: lines 3-39, ended by the timer. Not reflected, no
        ; score mode, a black background, and the digits' color.
        sta WSYNC               ; line 3
        lda #0
        sta VSYNC
        lda #VBLANK_TIMER
        sta TIM64T
        lda #0
        sta CTRLPF
        sta COLUBK
        sta PF0
        sta PF1
        sta PF2
        lda #WHITE
        sta COLUPF

        ; The digits' rows, looked up in the font.
        lda Count
        lsr
        lsr
        lsr
        lsr
        tax
        lda Times5,x
        sta Tens
        lda Count
        and #$0F
        tax
        lda Times5,x
        sta Ones
        ldy #4
GlyphRows:
        tya
        clc
        adc Tens
        tax
        lda GlyphTensL,x
        sta RowsPF1,y
        tya
        clc
        adc Ones
        tax
        lda GlyphOnesL,x
        sta RowsPF2,y
        dey
        bpl GlyphRows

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
        jmp Digits

        ; The kernel starts a page, so that no branch in it crosses one, as
        ; game-6c's zones do.
        ALIGN 256
Digits:
        sta WSYNC               ; picture lines 4-23
        lda RowsPF1,x           ;  4
        sta PF1                 ;  7
        lda RowsPF2,x           ; 11
        sta PF2                 ; 14: clock 42, in horizontal blank
        lda #0                  ; 16
        SLEEP 18                ; 34
        sta PF1                 ; 37: visible 43
        SLEEP 8                 ; 45
        sta PF2                 ; 48: visible 76
        dey
        bne DigitsSame
        inx
        ldy #4
DigitsSame:
        cpx #5
        bne Digits

        sta WSYNC               ; picture line 24
        lda #0
        sta PF1
        sta PF2
        ldx #167
Nothing:
        sta WSYNC               ; picture lines 25-191
        dex
        bne Nothing

        ; Overscan: lines 232-261, ended by the timer. The next frame's
        ; number.
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        lda #OVERSCAN_TIMER
        sta TIM64T
        sed
        lda Count
        clc
        adc #1
        sta Count
        cld
WaitOverscan:
        lda INTIM
        bne WaitOverscan
        sta WSYNC               ; line 261
        jmp Frame

        ALIGN 256
; game-6c's font tables, for digits 0-9: each digit's 5 rows, 3 cells each,
; as the registers want them: the tens in PF1's bits 3-1 (pixels 8-10), the
; ones in PF2's bits 0-2 (pixels 12-14, PF2 drawn bit 0 first).
GlyphTensL:
        .byte $0E, $0A, $0A, $0A, $0E, $04, $0C, $04, $04, $0E, $0E, $02, $0E, $08, $0E, $0E
        .byte $02, $0E, $02, $0E, $0A, $0A, $0E, $02, $02, $0E, $08, $0E, $02, $0E, $0E, $08
        .byte $0E, $0A, $0E, $0E, $02, $02, $02, $02, $0E, $0A, $0E, $0A, $0E, $0E, $0A, $0E
        .byte $02, $0E
GlyphOnesL:
        .byte $07, $05, $05, $05, $07, $02, $03, $02, $02, $07, $07, $04, $07, $01, $07, $07
        .byte $04, $07, $04, $07, $05, $05, $07, $04, $04, $07, $01, $07, $04, $07, $07, $01
        .byte $07, $05, $07, $07, $04, $04, $04, $04, $07, $05, $07, $05, $07, $07, $05, $07
        .byte $04, $07
; Each digit's offset into them.
Times5:
        .byte 0, 5, 10, 15, 20, 25, 30, 35, 40, 45

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
