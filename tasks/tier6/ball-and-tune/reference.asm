; Reference solution: the ball bouncing off the edges of the picture,
; with a repeating melody and a sound at each bounce.
; Imported from racer's reference/audio-4b.asm (see tasks/tier6/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - The picture is objects-2e's, frame for frame: the ball, 2 clocks by 2
;     lines in red, from visible clock 79 and picture line 95 on frame 1,
;     turning back at each edge it meets.
;   - Channel 0 plays 4A's melody, exactly as audio-4a does.
;   - Channel 1 plays the bounce sound from the frame after each bounce: a
;     high C for 2 frames and the C below it for 2, at volume 8, then
;     silence. A bounce while it sounds starts it again; two in one frame,
;     at a corner, start it once. C6 is AUDC1 4, AUDF1 14 (+2.5 cents); C5
;     ties between AUDC 4, AUDF 29 and AUDC 12, AUDF 9, and decision 0023
;     takes the previous step's AUDC, 4.
;
; The drivers (decision 0023): the music's on line 3, as audio-4a's, and the
; effects' on line 4, since both do not fit one line. A bounce in overscan
; sets Play; the effects driver, on the next frame, starts the sound from
; its first step. The effects driver's worst case is a step ending: 37
; cycles; starting the sound, 35.
;
; RAM: 2E's 4 bytes, the music's 2, the effects' 3.

        processor 6502
        include "vcs.h"

BALL_HEIGHT = 2
BALL_RIGHT = 160 - 2                    ; ball_x: 0..158
BALL_BOTTOM = 192 - BALL_HEIGHT         ; ball_y: 0..190
BALL_WIDTH_2 = $10                      ; CTRLPF: a ball 2 clocks wide
RED     = $46
NOTE    = 12                    ; AUDC0: the square wave of period 6
VOLUME  = 12
EFFECT  = 4                     ; AUDC1: the square wave of period 2
EFFECT_VOLUME = 8
OVERSCAN_TIMER = 35                     ; INTIM reads 0 during line 260

        seg.u vars
        org $80
BallX   ds 1                    ; visible clock of the ball's left edge
BallY   ds 1                    ; picture line of the ball's top
BallDX  ds 1                    ; +1 or -1 ($FF)
BallDY  ds 1                    ; +1 or -1 ($FF)
Step    ds 1                    ; the melody's step: 0-5
Left    ds 1                    ; its frames left, counting this one
Play    ds 1                    ; 1: start the bounce sound next frame
EffStep ds 1                    ; the bounce sound's step: 0-1
EffLeft ds 1                    ; its frames left; 0 when silent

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

        ; Picture line y's ENABL, in a: $FF on the ball's lines, 0
        ; elsewhere (bit 1 is the enable). 13 cycles.
        MAC BALL_VALUE
        tya                     ; 2: carry clear on the ball's lines:
        sec                     ; 2  y - ball_y, as a byte, is under 2
        sbc BallY               ; 3  only there
        cmp #BALL_HEIGHT        ; 2
        lda #0                  ; 2: $FF if carry is clear, 0 if set
        adc #$FF                ; 2
        ENDM

        ; Turn the velocity in {2} back if the position in {1} is at {3}
        ; and the velocity is {4} (1, or $FF for -1).
        MAC BOUNCE
        lda {1}
        cmp #{3}
        bne .Done
        lda {2}
        cmp #{4}
        bne .Done
        lda #0
        sec
        sbc {2}
        sta {2}
        lda #1                  ; play the bounce sound
        sta Play
.Done:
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
        lda #79
        sta BallX               ; ball_x = 79
        lda #95
        sta BallY               ; ball_y = 95
        lda #1
        sta BallDX              ; moving right
        sta BallDY              ; and down
        lda #0
        sta Play
        sta EffStep
        sta EffLeft
        lda #NOTE
        sta AUDC0
        lda #EFFECT
        sta AUDC1
        ; The music driver starts the melody on the first frame.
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

        ; The music driver, as audio-4a's.
        dec Left
        bne Hold
        ldx Step
        inx
        cpx #STEPS
        bne Next
        ldx #0
Next:   stx Step
        lda Frames,x
        sta Left
        lda Dividers,x
        sta AUDF0
        lda Volumes,x
        sta AUDV0
Hold:

        ; The effects driver: a bounce last frame starts the sound; else a
        ; sounding step counts down, and the next starts, or silence.
        sta WSYNC               ; line 4
        lda Play                ; 3
        beq EffRun              ; 2, or 3 taken
        lda #0                  ; 2
        sta Play                ; 3
        tax                     ; 2: step 0
        beq EffLoad             ; 3: always
EffRun: lda EffLeft             ; 3
        beq EffDone             ; 2, or 3 taken: silent
        dec EffLeft             ; 5
        bne EffDone             ; 2, or 3 taken
        ldx EffStep             ; 3
        inx                     ; 2
        cpx #EFF_STEPS          ; 2
        bne EffLoad             ; 2, or 3 taken
        lda #0                  ; 2: the sound has ended
        sta AUDV1               ; 3
        beq EffDone             ; 3: always
EffLoad:
        stx EffStep             ; 3
        lda EffFrames,x         ; 4
        sta EffLeft             ; 3
        lda EffDividers,x       ; 4
        sta AUDF1               ; 3
        lda #EFFECT_VOLUME      ; 2
        sta AUDV1               ; 3
EffDone:

        lda #RED
        sta COLUPF
        lda #BALL_WIDTH_2
        sta CTRLPF
        lda BallX
        clc
        adc #1                  ; the ball is drawn a clock left of a player
        ldx #RESBL - RESP0      ; the ball
        POSITION                ; line 5
        sta HMOVE               ; line 6: ends at cycle 3
        ldx #33
VBlankLoop:
        sta WSYNC               ; lines 7-39
        dex
        bne VBlankLoop
        ldy #0
        BALL_VALUE              ; for picture line 0, in line 39

        ; Picture: lines 40-231. y is the picture line.
        sta WSYNC               ; line 40
        sta ENABL
        lda #0
        sta VBLANK
        beq NextRow             ; always
PictureLoop:
        sta WSYNC               ; lines 41-231
        sta ENABL               ; ends at cycle 3, clock 9
NextRow:
        iny                     ; 5
        BALL_VALUE              ; 18: for the next line
        cpy #192                ; 20
        bne PictureLoop         ; 23
        IF >PictureLoop != >.
        ECHO "PictureLoop's branch crosses a page"
        ERR
        ENDIF

        ; Overscan: lines 232-261
        sta WSYNC               ; line 232
        lda #%00000010
        sta VBLANK
        lda #OVERSCAN_TIMER
        sta TIM64T              ; ends at cycle 11

        ; The edges, then the move.
        BOUNCE BallX, BallDX, 0, $FF
        BOUNCE BallX, BallDX, BALL_RIGHT, 1
        BOUNCE BallY, BallDY, 0, $FF
        BOUNCE BallY, BallDY, BALL_BOTTOM, 1
        lda BallX
        clc
        adc BallDX
        sta BallX
        lda BallY
        clc
        adc BallDY
        sta BallY

WaitOverscan:
        lda INTIM
        bne WaitOverscan
        sta WSYNC               ; line 261
        jmp Frame

        ; The melody, as audio-4a's.
STEPS = 6
Frames:
        .byte 30, 30, 30, 30, 60, 60
Dividers:
        .byte 19, 15, 14, 11, 9, 9
Volumes:
        .byte VOLUME, VOLUME, VOLUME, VOLUME, VOLUME, 0

        ; The bounce sound: C6, then C5, 2 frames each.
EFF_STEPS = 2
EffFrames:
        .byte 2, 2
EffDividers:
        .byte 14, 29

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
