; Reference solution: one player, on joystick 0, against a computer
; paddle, with a hit sound and no score.
; Imported from racer's reference/game-6b.asm (see tasks/tier8/NOTICE.md).
; The comments below are racer's, and use racer's names for its files and
; documents.
;
; Expected behavior:
;   - Every frame after the first is 262 lines, with VSYNC on for lines 0-2
;     and the output blanked outside lines 40-231, as in frame-0a.
;   - As objects-2f draws them: the left paddle, white, 2 clocks by 24
;     lines at visible clock 8; the right paddle, yellow, at 150; the ball,
;     red, 2 by 2. On frame 1 the paddles' tops are on picture line 84 and
;     the ball is at visible clock 79, picture line 95, moving left and down.
;   - Each frame, in overscan, in the sketch's order:
;     1. Joystick 0 up moves the left paddle up 2 lines, if its top is
;        below line 2; else down moves it down 2, if its top is above 167.
;     2. The right paddle moves a line toward the ball, as 2F's do: down if
;        right_y + aims[aim] < ball_y + 1 and right_y < 168, up if it is
;        greater and right_y > 0, with aims 0, 9, 17, 8, 16, 24.
;     3. A ball that met the left paddle in the frame's picture, moving
;        left, turns right; one that met the right paddle, moving right,
;        turns left, and the right paddle's aim moves on. Either way its
;        vertical velocity becomes -1, 0, or 1 as ball_y - paddle_y is below
;        8, below 16, or neither, and the hit sound plays.
;     4. The ball turns back from the top and bottom, as 2E's does.
;     5. A ball at visible clock 0 or 158 is served again: to clock 79,
;        line 95, moving left. Else it moves by its velocity.
;   - Channel 0 plays the hit sound from the frame after each hit: C6 for 3
;     frames, AUDC0 4, AUDF0 14 (+2.5 cents), volume 8, then silence.
;
; The kernel is objects-2f's. A meeting is the TIA's latch (decision 0025,
; TIA-COLLIDE-1): player 0 and the ball, CXP0FB's bit 6, for the left
; paddle; player 1 and the ball, CXP1FB's, for the right. Each paddle and
; the ball are drawn by objects of their own on every frame, so the latch is
; exactly where the program placed them. The latches are cleared at the end
; of vertical blank and read at the start of overscan; nothing latches in
; vertical blank (TIA-COLLIDE-2). The joystick is read once, in overscan,
; before the paddle moves (decision 0024). The hit sound's driver runs on
; line 3 (decision 0023): 27 cycles at worst, starting the sound.

        processor 6502
        include "vcs.h"

PADDLE_HEIGHT = 24
PADDLE_TOP_MAX = 192 - PADDLE_HEIGHT    ; paddle_y: 0..168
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

        seg.u vars
        org $80
BallX   ds 1                    ; visible clock of the ball's left edge
BallY   ds 1                    ; picture line of the ball's top
BallDX  ds 1                    ; +1 or -1 ($FF)
BallDY  ds 1                    ; +1, 0, or -1 ($FF)
PaddleY ds 2                    ; picture line of each paddle's top: left, right
Aim     ds 1                    ; the right paddle's aim, 0..5, an index into Aims
RightRow ds 1                   ; the right paddle's row for the next line
Stick   ds 1                    ; this frame's SWCHA
Hits    ds 2                    ; this frame's latches: left paddle, right
Target  ds 1                    ; right_y + aims[aim]
Play    ds 1                    ; 1: start the hit sound next frame
HitLeft ds 1                    ; the hit sound's frames left; 0 when silent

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

        ; Picture line y's values: RightRow = the right paddle's row, x =
        ; the left paddle's, a = ENABL ($FF on the ball's lines, 0
        ; elsewhere: bit 1 is the enable). 44 cycles.
        MAC ROW_VALUES
        tya                     ; 2
        sec                     ; 2
        sbc PaddleY+1           ; 3: y - right_y, as a byte
        tax                     ; 2
        lda PaddleRows,x        ; 4: never crosses a page
        sta RightRow            ; 3
        tya                     ; 2
        sec                     ; 2
        sbc PaddleY             ; 3: y - left_y
        tax                     ; 2
        lda PaddleRows,x        ; 4
        tax                     ; 2
        tya                     ; 2: carry clear on the ball's lines:
        sec                     ; 2  y - ball_y, as a byte, is under 2
        sbc BallY               ; 3  only there
        cmp #BALL_HEIGHT        ; 2
        lda #0                  ; 2: $FF if carry is clear, 0 if set
        adc #$FF                ; 2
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
        sta Aim                 ; aim 0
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
        sta PaddleY             ; both paddles at 84
        sta PaddleY+1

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

        ; The hit sound's driver: a hit last frame starts it; else it counts
        ; down, and its last frame silences it.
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
        ldx #30
VBlankLoop:
        sta WSYNC               ; lines 10-39
        dex
        bne VBlankLoop
        sta CXCLR               ; line 39: nothing has latched in vertical blank
        ldy #0
        ROW_VALUES              ; for picture line 0, in line 39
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
        sta VBLANK
        beq NextRow             ; always
PictureLoop:
        sta WSYNC               ; lines 41-231
        stx GRP0                ; ends at cycle 3, clock 9
        sta ENABL               ; ends at cycle 6, clock 18
        lda RightRow            ; 9
        sta GRP1                ; ends at cycle 12, clock 36
NextRow:
        iny                     ; 14
        ROW_VALUES              ; 58: for the next line
        cpy #192                ; 60
        bne PictureLoop         ; 63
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

        ; What met in the picture, before anything moves.
        lda CXP0FB
        and #$40
        sta Hits                ; the left paddle and the ball
        lda CXP1FB
        and #$40
        sta Hits+1              ; the right paddle and the ball
        lda SWCHA               ; the joystick, once a frame
        sta Stick

        ; 1. The player's paddle, two lines a frame.
        lda Stick
        and #$10                ; up: 0 while pushed
        bne NotUp
        lda PaddleY
        cmp #2
        bcc Steered             ; at the top
        sbc #2                  ; carry is set
        sta PaddleY
        bcs Steered             ; always
NotUp:  lda Stick
        and #$20                ; down
        bne Steered
        lda PaddleY
        cmp #167
        bcs Steered             ; at the bottom
        adc #2                  ; carry is clear
        sta PaddleY
Steered:

        ; 2. The computer's paddle, a line a frame toward its aim.
        ldy Aim
        lda PaddleY+1
        clc
        adc Aims,y
        sta Target              ; right_y + aims[aim], at most 192
        lda BallY
        clc
        adc #1                  ; ball_y + 1
        cmp Target
        beq Followed
        bcc FollowUp            ; the target is above
        lda PaddleY+1
        cmp #PADDLE_TOP_MAX
        bcs Followed            ; at the bottom
        inc PaddleY+1
        bne Followed            ; always
FollowUp:
        lda PaddleY+1
        beq Followed            ; at the top
        dec PaddleY+1
Followed:

        ; 3. Hits.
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
        ldy Aim                 ; the aim moves on
        iny
        cpy #AIM_COUNT
        bne SetAim
        ldy #0
SetAim: sty Aim
        ldx #1
        ; The third of paddle x the ball met sets its vertical velocity.
Third:  lda BallY
        sec
        sbc PaddleY,x           ; ball_y - paddle_y: -1..23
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

        ; 4. Top and bottom edges.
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

        ; 5. A ball past either paddle is served again; any other moves.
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

        ; The right paddle's aims: the row of it to meet the ball's lower line.
Aims:
        .byte 0, 9, 17, 8, 16, 24
AIM_COUNT = . - Aims

        ; The paddles' rows: 24 rows of %11000000, then zeros, for an index
        ; of y - paddle_y as a byte. Page-aligned, so a read never crosses a
        ; page.
        ALIGN 256
PaddleRows:
        ds PADDLE_HEIGHT, %11000000
        ds 256 - PADDLE_HEIGHT, 0

        org $FFFC
        .word Reset             ; reset vector
        .word Reset             ; IRQ/BRK vector (unused)
