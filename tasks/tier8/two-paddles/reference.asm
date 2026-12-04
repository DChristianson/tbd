; Reference solution: a paddle game on two paddle controllers, one player
; on each, with a hit sound and no score.
; Imported from racer's reference/game-7d.asm (see tasks/tier8/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - As 6B draws them: the left bat, white, 2 clocks by 24 lines at visible
;     clock 8; the right bat, yellow, at 150; the ball, red, 2 by 2. On
;     frame 1 the bats' tops are on picture line 84 and the ball is at
;     visible clock 79, picture line 95, moving left and down.
;   - Each frame, in the picture, paddle 0 and paddle 1 are read: each
;     one's read is the last picture line, 0 to 191, on which its input was
;     still 0, a line for each 3.8 hundredths of the knob (TIA-INPUT-2).
;   - Each frame, in overscan, in 6B's order:
;     1. Each bat's top goes to 168 less its paddle's read, the read at
;        most 168: the left bat's from paddle 0's, the right's from paddle
;        1's. A knob turned up moves its bat up the screen.
;     2. A ball that met the left bat in the frame's picture, moving left,
;        turns right; one that met the right bat, moving right, turns left.
;        Either way its vertical velocity becomes -1, 0, or 1 as ball_y -
;        bat_y is below 8, below 16, or neither, and the hit sound plays.
;     3. The ball turns back from the top and bottom, as 2E's does.
;     4. A ball at visible clock 0 or 158 is served again: to clock 79,
;        line 95, moving left. Else it moves by its velocity.
;   - Channel 0 plays the hit sound from the frame after each hit: C6 for 3
;     frames, AUDC0 4, AUDF0 14, volume 8, then silence, as 6B's.
;
; The paddles: VBLANK's bit 7 dumps them from overscan to the end of
; vertical blank, and the write of 0 that ends blanking on line 40 releases
; them, so a read is in picture lines. Both are tested on every picture
; line, with `bit INPTn / bmi / sty`: 8 cycles while the input is 0, 6
; once it is 1. Every line, so a read is within a line of the charge
; time: the finest resolution, which this kernel can afford.
;
; The kernel reads each line's rows through pointers set once a frame, one
; table for both bats and one for the ball, padded with zeros so that every
; line of the picture reads inside it. A line takes 61 cycles of 76 at
; worst, with both tests and three page-crossing reads; 6B's, which finds
; its rows by subtraction, takes 66 with no tests, and cannot fit them.
;
; A meeting is the TIA's latch, as in 6B: CXP0FB's bit 6 for the left bat
; and the ball, CXP1FB's for the right. The latches are cleared at the end
; of vertical blank and read at the start of overscan.

        processor 6502
        include "vcs.h"

BAT_HEIGHT = 24
BAT_TOP_MAX = 192 - BAT_HEIGHT          ; bat_y: 0..168
LEFT_X  = 8
RIGHT_X = 150
BALL_HEIGHT = 2
BALL_BOTTOM = 192 - BALL_HEIGHT         ; ball_y: 0..190
BALL_RIGHT = 158                        ; ball_x: 0..158
BALL_WIDTH_2 = $10                      ; CTRLPF: a ball 2 clocks wide
WHITE   = $0E
YELLOW  = $1E
RED     = $46
HIT_SOUND = 4                           ; AUDC0: the square wave of period 2
HIT_DIVIDER = 14                        ; C6
HIT_VOLUME = 8
HIT_FRAMES = 3
OVERSCAN_TIMER = 35                     ; INTIM reads 0 during line 260
DUMP    = $82                           ; VBLANK: blank, paddles dumped

        seg.u vars
        org $80
BallX   ds 1                    ; visible clock of the ball's left edge
BallY   ds 1                    ; picture line of the ball's top
BallDX  ds 1                    ; +1 or -1 ($FF)
BallDY  ds 1                    ; +1, 0, or -1 ($FF)
BatY    ds 2                    ; picture line of each bat's top: left, right
Read    ds 2                    ; this frame's paddle reads: 0, 1
Hits    ds 2                    ; this frame's latches: left bat, right
Play    ds 1                    ; 1: start the hit sound next frame
HitLeft ds 1                    ; the hit sound's frames left; 0 when silent
LeftPtr ds 2                    ; BatRows - left bat_y
RightPtr ds 2                   ; BatRows - right bat_y
BallPtr ds 2                    ; BallRows - ball_y
RightRow ds 1                   ; the right bat's row for the next line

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

        ; Point {1} at table {2} less the top in {3}: row 0 of the table is
        ; read on the top's line.
        MAC POINT
        lda #<{2}
        sec
        sbc {3}
        sta {1}
        lda #>{2}
        sbc #0
        sta {1}+1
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
        sta Play
        sta HitLeft
        lda #HIT_SOUND
        sta AUDC0
        lda #79
        sta BallX               ; ball_x = 79
        lda #95
        sta BallY               ; ball_y = 95
        lda #$FF
        sta BallDX              ; moving left
        lda #1
        sta BallDY              ; and down
        lda #84
        sta BatY                ; both bats at 84
        sta BatY+1

Frame:
        ; Vertical sync: lines 0-2, the paddles dumped.
        sta WSYNC               ; line 0
        lda #DUMP               ; bit 1 is VSYNC's too
        sta VSYNC
        sta VBLANK
        sta WSYNC               ; line 1
        sta WSYNC               ; line 2

        ; Vertical blank: lines 3-39
        sta WSYNC               ; line 3
        lda #0
        sta VSYNC

        ; The hit sound's driver, as 6B's.
        lda Play                ; 3
        beq HitRun              ; 2, or 3 taken
        lda #0                  ; 2
        sta Play                ; 3
        lda #HIT_FRAMES         ; 2
        sta HitLeft             ; 3
        lda #HIT_DIVIDER        ; 2
        sta AUDF0               ; 3
        lda #HIT_VOLUME         ; 2
        sta AUDV0               ; 3
        bne HitDone             ; 3: always
HitRun: lda HitLeft
        beq HitDone             ; silent
        dec HitLeft
        bne HitDone
        lda #0                  ; the sound has ended
        sta AUDV0
HitDone:

        lda #WHITE
        sta COLUP0
        lda #YELLOW
        sta COLUP1
        lda #RED
        sta COLUPF
        lda #BALL_WIDTH_2
        sta CTRLPF
        lda #LEFT_X
        ldx #0                  ; player 0
        POSITION                ; line 4
        lda #RIGHT_X            ; line 5
        ldx #1                  ; player 1
        POSITION                ; line 6
        lda BallX               ; line 7
        clc
        adc #1                  ; the ball is drawn a clock left of a player
        ldx #RESBL - RESP0      ; the ball
        POSITION                ; line 8
        sta HMOVE               ; line 9: ends at cycle 3

        ; This frame's pointers, and the reads' starting value: a paddle
        ; already charged on line 40 reads 0.
        POINT LeftPtr, BatRows, BatY
        POINT RightPtr, BatRows, BatY+1
        POINT BallPtr, BallRows, BallY
        lda #0
        sta Read
        sta Read+1
        ldx #29
VBlankLoop:
        sta WSYNC               ; lines 10-38
        dex
        bne VBlankLoop
        sta WSYNC               ; line 39
        sta CXCLR               ; nothing has latched in vertical blank
        ; Picture line 0's values: x the left bat's row, RightRow the
        ; right's, a ENABL.
        ldy #0
        lda (RightPtr),y
        sta RightRow
        lda (LeftPtr),y
        tax
        lda (BallPtr),y
        jmp Picture             ; over the padding to the kernel's page

        ; Picture: lines 40-231. y is the picture line. The kernel starts a
        ; page, so that its loop's branch does not cross one.
        ALIGN 256
Picture:
        sta WSYNC               ; line 40
        stx GRP0
        sta ENABL
        lda RightRow
        sta GRP1
        lda #0
        sta VBLANK              ; ends at cycle 17: blanking off, released
        beq Tests               ; always
PictureLoop:
        sta WSYNC               ; lines 41-231
        stx GRP0                ; ends at cycle 3, clock 9
        sta ENABL               ; ends at cycle 6, clock 18
        lda RightRow            ; 9
        sta GRP1                ; ends at cycle 12, clock 36
        ; The paddles, while each still reads 0: 8 cycles each, or 6.
Tests:  bit INPT0               ; 15
        bmi Charged0            ; 17, or 18 taken
        sty Read                ; 20
Charged0:
        bit INPT1               ; 23
        bmi Charged1            ; 25, or 26
        sty Read+1              ; 28
Charged1:
        ; The next line's values: 5 cycles each, or 6 across a page.
        iny                     ; 30
        lda (RightPtr),y        ; 36
        sta RightRow            ; 39
        lda (LeftPtr),y         ; 45
        tax                     ; 47
        lda (BallPtr),y         ; 53
        cpy #192                ; 55
        bne PictureLoop         ; 58, and sta WSYNC 61
        IF >PictureLoop != >.
        ECHO "PictureLoop's branch crosses a page"
        ERR
        ENDIF

        ; Overscan: lines 232-261, the paddles dumped.
        sta WSYNC               ; line 232
        lda #DUMP
        sta VBLANK
        lda #OVERSCAN_TIMER
        sta TIM64T              ; ends at cycle 11

        ; What met in the picture, before anything moves.
        lda CXP0FB
        and #$40
        sta Hits                ; the left bat and the ball
        lda CXP1FB
        and #$40
        sta Hits+1              ; the right bat and the ball

        ; 1. Each bat to 168 less its paddle's read, the read at most 168.
        ldx #1
Bats:   lda Read,x
        cmp #BAT_TOP_MAX
        bcc BatIn
        lda #BAT_TOP_MAX
BatIn:  eor #$FF                ; 255 - read
        sec
        sbc #255 - BAT_TOP_MAX  ; 168 - read: no borrow, as read <= 168
        sta BatY,x
        dex
        bpl Bats

        ; 2. Hits.
        lda Hits
        beq NotLeft
        lda BallDX
        bpl NotLeft             ; not moving left
        lda #1
        sta BallDX
        ldx #0
        beq Third               ; always
NotLeft:
        lda Hits+1
        beq Edges
        lda BallDX
        bmi Edges               ; not moving right
        lda #$FF
        sta BallDX
        ldx #1
        ; The third of bat x the ball met sets its vertical velocity.
Third:  lda BallY
        sec
        sbc BatY,x              ; ball_y - bat_y
        bmi Top
        cmp #8
        bcc Top
        cmp #16
        bcc Middle
        lda #1                  ; the bottom third
        bne SetDY               ; always
Top:    lda #$FF
        bne SetDY               ; always
Middle: lda #0
SetDY:  sta BallDY
        lda #1                  ; play the hit sound
        sta Play

        ; 3. Top and bottom edges.
Edges:
        lda BallY
        bne NotTop
        lda BallDY
        bpl Served              ; at the top, not moving up
        lda #1
        sta BallDY
        bne Served              ; always
NotTop:
        cmp #BALL_BOTTOM
        bne Served
        lda BallDY
        cmp #1
        bne Served              ; at the bottom, not moving down
        lda #$FF
        sta BallDY

        ; 4. A ball past either bat is served again; any other moves.
Served:
        lda BallX
        beq Serve
        cmp #BALL_RIGHT
        bne Move
Serve:  lda #79
        sta BallX
        lda #95
        sta BallY
        lda #$FF
        sta BallDX
        bne Moved               ; always
Move:
        lda BallX
        clc
        adc BallDX
        sta BallX
        lda BallY
        clc
        adc BallDY
        sta BallY
Moved:

WaitOverscan:
        lda INTIM
        bne WaitOverscan
        sta WSYNC               ; line 261
        jmp Frame

        ; The bats' rows: 24 of %11000000, with zeros on both sides, so that
        ; BatRows - bat_y + y is inside the table for any bat_y 0..168 and
        ; picture line y 0..192 (192: the line after the last, read and not
        ; drawn).
        ds BAT_TOP_MAX, 0
BatRows:
        ds BAT_HEIGHT, %11000000
        ds 192 + 1 - BAT_HEIGHT, 0

        ; The ball's ENABL values, the same way, for ball_y 0..190.
        ds BALL_BOTTOM, 0
BallRows:
        ds BALL_HEIGHT, %00000010
        ds 192 + 1 - BALL_HEIGHT, 0

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
