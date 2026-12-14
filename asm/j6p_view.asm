; ---------------------------------------------------------------------------
; J6P viewer for Atari 8-bit (MADS). Decodes picture.j6p and shows it.
;
;   mads j6p_view.asm -o:view.xex        (picture.j6p next to this file)
;   or: j6p xex picture.j6p view.xex     (does the same from Python)
;
; The screen is switched off while decoding (faster: no ANTIC DMA), then
; a display list for ANTIC D, E or F is built from the file header.
; ---------------------------------------------------------------------------

FILE        = $4000
SCREEN      = $8010             ; line 102 starts at $9000 (4K boundary)
SCREEN2     = $9000
DLIST       = $7f00
LINES1      = 102               ; lines before the 4K boundary (40 bytes each)

SDMCTL      = $022f
SDLSTL      = $0230
COLOR0      = $02c4
COLOR1      = $02c5
COLOR2      = $02c6
COLOR4      = $02c8
DMACTL      = $d400
RTCLOK      = $14

dlp         = $a8               ; word: display list write pointer
lines       = $aa
dlmode      = $ab

            org $2000

main        lda #0
            sta SDMCTL
            sta DMACTL

; clear the screen area ($8010-$9fff)
            lda #<SCREEN
            sta dlp
            lda #>SCREEN
            sta dlp+1
            ldy #0
            tya
clr_scr     sta (dlp),y
            iny
            bne clr_scr
            inc dlp+1
            ldx dlp+1
            cpx #$a0
            bne clr_scr

            lda #<FILE
            sta J6P_HDR
            lda #>FILE
            sta J6P_HDR+1
            lda #<SCREEN
            sta J6P_DST
            lda #>SCREEN
            sta J6P_DST+1
            lda #40
            sta J6P_STRIDE
            jsr j6p_decode
            bcc decoded
            lda #$34            ; not a J6P file: red background
            sta COLOR4
            lda #0
            sta SDMCTL
halt        jmp halt

; display list: 3 x 8 blank lines, LMS SCREEN, lines, LMS $9000 at line 102
decoded     lda FILE+4
            sta dlmode
            lda FILE+7
            sta lines
            lda #<DLIST
            sta dlp
            lda #>DLIST
            sta dlp+1
            ldy #0
            lda #$70
            jsr put
            jsr put
            jsr put
            lda dlmode
            ora #$40
            jsr put
            lda #<SCREEN
            jsr put
            lda #>SCREEN
            jsr put
            ldx #1
dl_line     cpx lines
            beq dl_end
            cpx #LINES1
            bne dl_plain
            lda dlmode
            ora #$40
            jsr put
            lda #<SCREEN2
            jsr put
            lda #>SCREEN2
            jsr put
            jmp dl_next
dl_plain    lda dlmode
            jsr put
dl_next     inx
            bne dl_line
dl_end      lda #$41
            jsr put
            lda #<DLIST
            jsr put
            lda #>DLIST
            jsr put

; colors from the header
            lda dlmode
            cmp #$0f
            bne col_de
            lda FILE+9
            sta COLOR2          ; background
            sta COLOR4          ; border
            lda FILE+10
            sta COLOR1          ; pixel luminance
            jmp show
col_de      lda FILE+9
            sta COLOR4
            lda FILE+10
            sta COLOR0
            lda FILE+11
            sta COLOR1
            lda FILE+12
            sta COLOR2

show        lda #<DLIST
            sta SDLSTL
            lda #>DLIST
            sta SDLSTL+1
            lda #$22            ; normal playfield, DL DMA on
            sta SDMCTL
forever     jmp forever

put         sta (dlp),y
            iny
            bne put_ok
            inc dlp+1
put_ok      rts

            icl 'j6p_decode.asm'

            org FILE
            ins 'picture.j6p'

            run main
