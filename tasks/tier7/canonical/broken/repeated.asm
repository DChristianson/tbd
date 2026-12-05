; Broken: the right half of the playfield is never cleared, so it repeats
; the 42 at pixels 28-30 and 32-34. Must fail check.toml's image.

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
        SLEEP 34                ; 48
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
