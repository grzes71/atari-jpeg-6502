; ---------------------------------------------------------------------------
; J6P decoder for 6502 (MADS syntax) - see spec-2.0.0.md
;
; Call:   set J6P_HDR (zero page word) = address of the .j6p file
;         set J6P_DST (zero page word) = screen memory address
;         set J6P_STRIDE               = bytes per screen line (40 normally)
;         jsr j6p_decode
; Return: carry clear = ok, carry set = not a J6P file
;
; Works for ANTIC D/E (4 colors, template 0) and F (2 colors, template 1).
; Pixels are decoded in row order. Three unpacked row buffers (1 byte per
; pixel) give the neighbours for the context; the decoded pixels are packed
; straight into screen memory.
;
; Relocate by changing the equates below. Memory used besides the code:
;   J6P_BUFS   $0400 bytes   row buffers (3 x 324)
;   J6P_TABS   $0100 bytes   rank tables for D/E, shift tables
;   J6P_RANKF  $0400 bytes   rank-0 table for F (page aligned)
; ---------------------------------------------------------------------------

J6P_ZP      = $80               ; $80-$a3 used
J6P_BUFS    = $3000
J6P_TABS    = $3400
J6P_RANKF   = $3800               ; must be a multiple of $400

J6P_HDR     = J6P_ZP+$00        ; word: file address
J6P_DST     = J6P_ZP+$02        ; word: screen pointer
J6P_STRIDE  = J6P_ZP+$04        ; byte: screen line length in bytes
bits        = J6P_ZP+$05        ; bit buffer with sentinel
runlo       = J6P_ZP+$06
runhi       = J6P_ZP+$07
gk          = J6P_ZP+$09
glo         = J6P_ZP+$0a
ghi         = J6P_ZP+$0b
widthlo     = J6P_ZP+$0c
widthhi     = J6P_ZP+$0d
rowsleft    = J6P_ZP+$0e
seglen      = J6P_ZP+$0f
xbaselo     = J6P_ZP+$10
xbasehi     = J6P_ZP+$11
win         = J6P_ZP+$12        ; D/E: U<<2|UL     F: ua (ULL UL U UR URR)
ub          = J6P_ZP+$13        ; F: UUL UU UUR
lft         = J6P_ZP+$14        ; D/E: L<<4        F: L<<1|LL
acc         = J6P_ZP+$15        ; byte being packed
val         = J6P_ZP+$17
tmp         = J6P_ZP+$18
isf         = J6P_ZP+$19        ; 0 = D/E, 1 = F
radd        = J6P_ZP+$1a        ; stride - bytes per row
tptr        = J6P_ZP+$1b        ; word: F rank table pointer (lo always 0)
bcur        = J6P_ZP+$1d        ; buffer index of current row (0..2)
p_cur       = J6P_ZP+$1e        ; word: current row buffer + 2 + xbase
p_up        = J6P_ZP+$20        ; word: row above
p_up2       = J6P_ZP+$22        ; word: two rows above

RANK0       = J6P_TABS
RANK1       = J6P_TABS+$40
RANK2       = J6P_TABS+$80
RANK3       = J6P_TABS+$c0

BUFLEN      = 324               ; 2 pad + 320 + 2 pad

; ---------------------------------------------------------------------------
j6p_decode
            ldy #0
            lda (J6P_HDR),y
            cmp #$4a            ; 'J'
            bne bad
            iny
            lda (J6P_HDR),y
            cmp #$36            ; '6'
            bne bad
            iny
            lda (J6P_HDR),y
            cmp #$50            ; 'P'
            bne bad
            iny
            lda (J6P_HDR),y
            cmp #$31            ; '1'
            beq hdr_ok
bad         sec
            rts

hdr_ok      ldx #0
            iny
            lda (J6P_HDR),y     ; mode
            cmp #$0f
            bne not_f
            inx
not_f       stx isf
            iny
            lda (J6P_HDR),y
            sta widthlo
            iny
            lda (J6P_HDR),y
            sta widthhi
            iny
            lda (J6P_HDR),y
            sta rowsleft        ; height <= 200

; bytes per row -> radd = stride - width/4 (D/E) or width/8 (F)
            lda widthhi
            sta tmp
            lda widthlo
            lsr tmp
            ror
            lsr tmp
            ror
            ldx isf
            beq bpr_ok
            lsr tmp
            ror
bpr_ok      sta tmp
            lda J6P_STRIDE
            sec
            sbc tmp
            sta radd

; clear row buffers
            lda #0
            tax
clr         sta J6P_BUFS,x
            sta J6P_BUFS+$100,x
            sta J6P_BUFS+$200,x
            sta J6P_BUFS+$300,x
            inx
            bne clr

; unpack ranking table
            ldy #16
            lda isf
            bne unpack_f

            ldx #0
ue          lda (J6P_HDR),y
            sta tmp
            and #3
            sta RANK3,x
            lsr tmp
            lsr tmp
            lda tmp
            and #3
            sta RANK2,x
            lsr tmp
            lsr tmp
            lda tmp
            and #3
            sta RANK1,x
            lsr tmp
            lsr tmp
            lda tmp
            sta RANK0,x
            iny
            inx
            cpx #64
            bne ue
            lda #16+64
            bne set_src

unpack_f    lda #<J6P_RANKF
            sta smc_uf+1
            lda #>J6P_RANKF
            sta smc_uf+2
uf_byte     lda (J6P_HDR),y
            sta tmp
            ldx #8
uf_bit      lda #0              ; F pixels are kept as 0 or 9 (bit 0 and bit 3)
            asl tmp
            bcc uf_store
            lda #9
uf_store
smc_uf      sta $ffff
            inc smc_uf+1
            bne uf_nc
            inc smc_uf+2
uf_nc       dex
            bne uf_bit
            iny
            cpy #16+128
            bne uf_byte
            lda #16+128

; bitstream starts after header + table
set_src     clc
            adc J6P_HDR
            sta smc_src+1
            lda J6P_HDR+1
            adc #0
            sta smc_src+2
            lda #$80            ; empty bit buffer (sentinel only)
            sta bits
            lda #0
            sta bcur
            lda #1              ; packing sentinel
            sta acc
            jsr getgamma        ; first run

; ---------------------------------------------------------------------------
row_loop    lda #0
            sta xbaselo
            sta xbasehi
            sta lft
            sta win
            sta tptr
            lda #>J6P_RANKF
            sta tptr+1
            jsr set_bases
            lda isf
            beq seg_go
; F: win = (up[0]<<1 | up[1]) << 3, ub = up2[0]
            ldy #0
            lda (p_up),y
            and #8
            asl
            sta tmp
            iny
            lda (p_up),y
            and #8
            ora tmp
            sta win
            dey
            lda (p_up2),y
            and #1
            sta ub
            jmp seg_go

seg_loop    jsr set_bases
; seglen = min(160, width - xbase)
seg_go      lda widthlo
            sec
            sbc xbaselo
            tax
            lda widthhi
            sbc xbasehi
            bne seg_full
            cpx #160
            bcc seg_x
seg_full    ldx #160
seg_x       stx seglen

            ldx #0
            lda isf
            bne do_f
            jsr pix_e
            jmp seg_done
do_f        jsr pix_f
seg_done    lda xbaselo
            clc
            adc seglen
            sta xbaselo
            bcc sd1
            inc xbasehi
sd1         lda xbaselo
            cmp widthlo
            lda xbasehi
            sbc widthhi
            bcc seg_loop

; end of row: skip the rest of the screen line, rotate buffers
            lda J6P_DST
            clc
            adc radd
            sta J6P_DST
            bcc rr1
            inc J6P_DST+1
rr1         ldx bcur
            inx
            cpx #3
            bne rr2
            ldx #0
rr2         stx bcur
            dec rowsleft
            beq done
            jmp row_loop
done        clc
            rts

; ---------------------------------------------------------------------------
; set_bases: p_cur/p_up/p_up2 = row buffers + 2 + xbase; patch pixel loops.
; cur = buf[bcur], up = buf[bcur+2 mod 3], up2 = buf[bcur+1 mod 3]
set_bases   ldx bcur
            lda buflo,x
            clc
            adc xbaselo
            sta p_cur
            lda bufhi,x
            adc xbasehi
            sta p_cur+1
            lda upidx,x
            tay
            lda buflo,y
            clc
            adc xbaselo
            sta p_up
            lda bufhi,y
            adc xbasehi
            sta p_up+1
            lda up2idx,x
            tay
            lda buflo,y
            clc
            adc xbaselo
            sta p_up2
            lda bufhi,y
            adc xbasehi
            sta p_up2+1
; patch: E stores/loads
            lda p_cur
            sta smc_cur_e+1
            sta smc_cur_f+1
            lda p_cur+1
            sta smc_cur_e+2
            sta smc_cur_f+2
            lda p_up
            sta smc_up_e+1
            lda p_up+1
            sta smc_up_e+2
; F: up[x+2], up2[x+1]
            lda p_up
            clc
            adc #2
            sta smc_up_f+1
            lda p_up+1
            adc #0
            sta smc_up_f+2
            lda p_up2
            clc
            adc #1
            sta smc_up2_f+1
            lda p_up2+1
            adc #0
            sta smc_up2_f+2
            rts

buflo       dta l(J6P_BUFS+2), l(J6P_BUFS+2+BUFLEN), l(J6P_BUFS+2+2*BUFLEN)
bufhi       dta h(J6P_BUFS+2), h(J6P_BUFS+2+BUFLEN), h(J6P_BUFS+2+2*BUFLEN)
upidx       dta 2, 0, 1
up2idx      dta 1, 2, 0
mul4        dta 0, 4, 8, 12
mul16       dta 0, 16, 32, 48
mul1        dta 0, 1, 2, 3
pagetab     dta >J6P_RANKF, 0, 0, 0, 0, 0, 0, 0, 0, >J6P_RANKF+2

; ---------------------------------------------------------------------------
; Bit reader. getbit leaves the next bit in carry and keeps X and Y.
; The macro is the inline fast path; refill is taken once every 8 bits.
            .macro NEXTBIT
            asl bits
            bne @+
            jsr refill
@
            .endm

getbit      NEXTBIT
            rts

refill
smc_src     lda $ffff
            inc smc_src+1
            bne rf1
            inc smc_src+2
rf1         sec
            rol
            sta bits
            rts

; Elias gamma -> run = value - 1. Keeps X and Y.
getgamma    lda #0
            sta gk
            sta ghi
            beq gg_zero
; entry with the first 0 bit already read (runlo/runhi are 0 at a miss)
gamma_tail  lda #1
            sta gk
            lda #0
            sta ghi
gg_zero     NEXTBIT
            bcs gg_one
            inc gk
            bne gg_zero
gg_one      lda #1
            sta glo
            ldy gk              ; Y is free here: callers reload it
            beq gg_done
gg_bits     NEXTBIT
            rol glo
            rol ghi
            dey
            bne gg_bits
gg_done     lda glo
            sec
            sbc #1
            sta runlo
            lda ghi
            sbc #0
            sta runhi
            rts

; ---------------------------------------------------------------------------
; D/E pixel loop, X = 0..seglen-1. Context = L<<4 | U<<2 | UL.
pix_e
smc_up_e    ldy $ffff,x         ; U
            lda win
            lsr
            lsr
            ora mul4,y          ; win = U<<2 | UL
            sta win
            ora lft
            tay                 ; Y = context
            lda runlo
            bne pe_hit
            lda runhi
            beq pe_miss
            dec runhi
pe_hit      dec runlo
            lda RANK0,y
pe_got
smc_cur_e   sta $ffff,x
            tay
            lda mul16,y
            sta lft
            lda acc
            asl
            asl
            ora mul1,y          ; | pixel (Y = pixel)
            sta acc
            bcs pe_store
pe_next     inx
            cpx seglen
            bne pix_e
            rts
pe_store    ldy #0
            sta (J6P_DST),y
            inc J6P_DST
            bne pe_nc
            inc J6P_DST+1
pe_nc       lda #1
            sta acc
            jmp pe_next

pe_miss     NEXTBIT
            bcs pe_m23
            lda RANK1,y
            jmp pe_mgot
pe_m23      NEXTBIT
            bcs pe_m3
            lda RANK2,y
            jmp pe_mgot
pe_m3       lda RANK3,y
pe_mgot     sta val
            NEXTBIT             ; gamma 1 (run stays 0) is the common case
            bcs pe_mrun
            jsr gamma_tail
pe_mrun     lda val
            jmp pe_got

; ---------------------------------------------------------------------------
; F pixel loop. Pixels are stored as 0 or 9, so one row buffer serves as
; both the U row (bit 3) and the UU row (bit 0).
; Context = (L<<1|LL) * 256 + (ULL UL U UR URR UUL UU UUR)
;   win = ULL..URR in bits 7..3, ub = UUL UU UUR in bits 2..0
pix_f       lda win
            asl
smc_up_f    ora $ffff,x         ; up[x+2] (0/9)
            and #$f8
            sta win
            lda ub
            asl
smc_up2_f   ora $ffff,x         ; up2[x+1] (0/9)
            and #7
            sta ub
            ora win
            tay                 ; Y = low context byte
            lda runlo
            bne pf_hit
            lda runhi
            beq pf_miss
            dec runhi
pf_hit      dec runlo
            lda (tptr),y
pf_got
smc_cur_f   sta $ffff,x
            tay                 ; Y = pixel (0/9)
            lsr                 ; carry = pixel bit
            rol acc
            bcs pf_store
pf_cont     lda tptr+1
            lsr                 ; old L (bit 1 of the page) -> new LL
            and #1
            ora pagetab,y       ; RANKF page | pixel << 1
            sta tptr+1          ; page = RANKF + (L<<1 | LL)
            inx
            cpx seglen
            bne pix_f
            rts
pf_store    sty val
            lda acc
            ldy #0
            sta (J6P_DST),y
            inc J6P_DST
            bne pf_nc
            inc J6P_DST+1
pf_nc       lda #1
            sta acc
            ldy val
            jmp pf_cont

pf_miss     lda (tptr),y
            eor #9
            sta val
            NEXTBIT             ; gamma 1 (run stays 0) is the common case
            bcs pf_mrun
            jsr gamma_tail
pf_mrun     lda val
            jmp pf_got
