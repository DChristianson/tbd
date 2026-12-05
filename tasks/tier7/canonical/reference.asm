; Reference solution: a fixed two-digit number, 42, in a font of digits
; 3 cells wide and 5 tall, near the top left of a black screen.
; Adapted from the score display in racer's reference/game-6c.asm (see
; tasks/tier7/NOTICE.md): its frame, its score kernel and its font tables,
; with one number instead of two scores. The comments use racer's names for
; its files and target-model facts.
;
; Expected behavior (checked by check.toml):
;   - Every frame after the first is 262 lines, VSYNC is on for frame lines
;     0-2, and output is blanked outside frame lines 40-231.
;   - Picture lines 4-23 show the 4 in playfield pixels 8-10 and the 2 in
;     pixels 12-14, each glyph row 4 lines tall, in white; every other clock
;     of the picture is black.
;
; The digits are in the left half's PF1 (bits 3-1, pixels 8-10) and PF2
; (bits 0-2, pixels 12-14, PF2 drawn bit 0 first), written in horizontal
; blank as game-6c's score kernel writes them. The right half would repeat
; them, so PF1 and PF2 are cleared in their right-half windows (TIA-PF-5):
; PF1 at visible clock 43, PF2 at 76, the same cycles as game-6c's.

        processor 6502
        include "vcs.h"
NO_ILLEGAL_OPCODES = 1          ; SLEEP pads odd cycles with `bit VSYNC`
        include "macro.h"

WHITE   = $0E
VBLANK_TIMER = 43               ; INTIM reads 0 during line 38
OVERSCAN_TIMER = 35             ; INTIM reads 0 during line 260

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

; The number's 5 rows, from game-6c's font tables: the 4's (its GlyphTensL
; at offset 20) for PF1, and the 2's (its GlyphOnesL at offset 10) for PF2.
RowsPF1:
        .byte $0A, $0A, $0E, $02, $02
RowsPF2:
        .byte $07, $04, $07, $01, $07

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
