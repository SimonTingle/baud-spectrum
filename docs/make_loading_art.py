from PIL import Image, ImageDraw, ImageFont

W, H = 68, 26
BT, BL = 3, 4  # border rows top/bottom, cols left/right
URL = "http://www.simontingle.com"
PROG = "Program: simontingle"
RED, CYAN = 0, 1


def band(r):
    return RED if (r // 1) % 2 == 0 else CYAN  # 1-row stripes


ch = {RED: "▓", CYAN: "░"}
col = {RED: (215, 0, 0), CYAN: (0, 215, 215)}
grid = []
cols = []
for r in range(H):
    row = ""
    cr = []
    for c in range(W):
        inpaper = BT <= r < H - BT and BL <= c < W - BL
        if inpaper:
            row += " "
            cr.append(None)
        else:
            b = band(r)
            row += ch[b]
            cr.append(col[b])
    grid.append(row)
    cols.append(cr)


def put(r, t):
    c = (W - len(t)) // 2
    grid[r] = grid[r][:c] + t + grid[r][c + len(t) :]


put(H // 2, " ".join(URL))
put(H // 2 + 3, PROG)
put(BT + 1, "BAUD-SPECTRUM  tape loader")
put(H - BT - 2, "Bytes: " + URL + "  [turbo]") if False else None
art = "\n".join(grid)
open("docs/loading.txt", "w").write(art)
# PNG
f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 20)
fb = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 20)
cw, chh = 12, 24
img = Image.new("RGB", (W * cw, H * chh), (215, 215, 215))
d = ImageDraw.Draw(img)
for r in range(H):
    for c in range(W):
        if cols[r][c]:
            d.rectangle([c * cw, r * chh, (c + 1) * cw - 1, (r + 1) * chh - 1], fill=cols[r][c])
for r in range(BT, H - BT):
    d.rectangle([BL * cw, r * chh, (W - BL) * cw - 1, (r + 1) * chh - 1], fill=(215, 215, 215))
BIG = H // 2
for r in range(H):
    if r == BIG:
        continue
    line = grid[r]
    for c, chr_ in enumerate(line):
        if cols[r][c] is None and chr_ != " ":
            d.text((c * cw, r * chh), chr_, font=fb, fill=(0, 0, 0))
fbig = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 36)
w = d.textlength(URL, font=fbig)
d.text(((W * cw - w) / 2, BIG * chh - 6), URL, font=fbig, fill=(0, 0, 0))
img = img.resize((img.width * 2, img.height * 2), Image.NEAREST)
img.save("docs/loading.png")
print(img.size)
