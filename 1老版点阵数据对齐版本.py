# buid_mbmf.py
# -*- coding: utf-8 -*-
"""
BMF v3 生成与预览（ASCII 半宽 / 中文全宽）
- 布局：左侧=文本判断(宽 = “字号”整块宽 * 1.5) + 字体预览(剩余)；右侧=字号窄栏
- 高度联动（稳定）：文本判断区 & 字体预览区的高度 = 字号区高度（防抖，无闪烁）
- 字体预览支持按像素宽度自动换行
- 主预览：滚轮缩放、左键拖动平移；两种背景色 + 分格背景
- 阈值带数值、字间距、添加/删除字号
- 导出 BMF v3（width/height/advance/bitpacked bitmap）
"""

import os, struct, tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser
from PIL import Image, ImageDraw, ImageFont, ImageTk

# 默认路径
DEFAULT_FONT   = r"C:\Users\82542\Desktop\MicroPython-uFont-Tools-master\新建文件夹\MapleMono-NF-CN-SemiBold.ttf"
DEFAULT_TEXT   = r"C:\Users\82542\Desktop\MicroPython-uFont-Tools-master\简单字体.py"
DEFAULT_PREVIEW= "mM式mjJ撒m电D，,.。-#@￥F"

def is_ascii_halfwidth(ch: str) -> bool:
    cp = ord(ch) if ch else 0
    return 0x20 <= cp <= 0x7E

class BMFGeneratorGUI:
    def __init__(self, root):
        self.root = root
        root.title("BMF v3 生成与预览（ASCII 半宽 / 中文全宽）")

        self.font_path   = tk.StringVar(value=DEFAULT_FONT)
        self.text_path   = tk.StringVar(value=DEFAULT_TEXT)
        self.sample_text = tk.StringVar(value=DEFAULT_PREVIEW)

        self.threshold = tk.IntVar(value=143)
        self.zoom      = tk.DoubleVar(value=6.0)
        self.spacing   = tk.IntVar(value=0)

        self.bg1 = (16, 20, 28)
        self.bg2 = (220, 60, 60)
        self.tile_bg = tk.BooleanVar(value=True)

        self.charset       = ""
        self.font_cache    = {}
        self._font_preview = None

        # 防抖/缓存
        self._sync_timer  = None
        self._last_h      = -1
        self._last_side_w = -1

        self._build_ui()
        self._bind_events()

        self._load_font()
        self._load_text()
        self._refresh_preview()
        self.root.after(80, self._sync_metrics)  # 首次同步（高度 + 宽度比例）
        self._refresh_font_preview()

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8); top.pack(fill="x")
        ttk.Label(top,text="字体:").grid(row=0,column=0,sticky="w")
        ttk.Entry(top,textvariable=self.font_path,width=80).grid(row=0,column=1,sticky="we",padx=4)
        ttk.Button(top,text="浏览...",command=self._browse_font).grid(row=0,column=2)
        ttk.Label(top,text="文本:").grid(row=1,column=0,sticky="w")
        ttk.Entry(top,textvariable=self.text_path,width=80).grid(row=1,column=1,sticky="we",padx=4)
        ttk.Button(top,text="浏览...",command=self._browse_text).grid(row=1,column=2)
        top.columnconfigure(1,weight=1)

        # 中段：左 info（两列），右 side（字号）
        mid = ttk.Frame(self.root, padding=(8,0,8,0)); mid.pack(fill="x")

        self.info = ttk.Frame(mid); self.info.grid(row=0,column=0,sticky="we")
        # col0 文本判断（固定像素宽 = 1.5×“字号”整块宽），col1 字体预览（吃剩余）
        self.info.columnconfigure(0, weight=0)
        self.info.columnconfigure(1, weight=1)

        # 文本判断
        self.lf_snip = ttk.LabelFrame(self.info, text="文本判断")
        self.lf_snip.grid(row=0,column=0,sticky="nwe",padx=(0,8))
        self.txt_snip = tk.Text(self.lf_snip, wrap="word", height=8,width=24,
                                bg="#f6f7f9", relief="flat", fg="#666",
                                font=("Microsoft YaHei UI", 9))
        self.txt_snip.pack(fill="both", expand=True, padx=6, pady=6)
        self.txt_snip.configure(state="disabled")

        # 字体预览
        self.lf_prev = ttk.LabelFrame(self.info, text="字体预览")
        self.lf_prev.grid(row=0,column=1,sticky="nwe")
        self.font_canvas = tk.Canvas(self.lf_prev, bg="#0c0c0c", height=140, highlightthickness=0)
        self.font_canvas.pack(fill="both", expand=True, padx=6, pady=6)
        self.font_canvas.bind("<Configure>", lambda e: self._refresh_font_preview())

        # 右侧：字号（绿色整块）
        self.side = ttk.LabelFrame(mid, text="字号"); self.side.grid(row=0,column=1,sticky="nw",padx=(12,0))
        self.size_list = tk.Listbox(self.side, height=6, width=6, exportselection=False, selectmode="browse")
        self.size_list.grid(row=0,column=0,sticky="n", padx=8, pady=(6,2))
        for s in (8,16,32,48): self.size_list.insert(tk.END,str(s))
        self.size_list.selection_clear(0, tk.END)
        self.size_list.selection_set(self.size_list.size()-1)
        self.size_list.activate(self.size_list.size()-1)

        self.ctrl_panel = ttk.Frame(self.side)
        self.ctrl_panel.grid(row=1,column=0,sticky="nw",padx=8,pady=(0,8))
        ttk.Label(self.ctrl_panel,text="添加:").grid(row=0,column=0,sticky="w")
        self.new_size = tk.IntVar(value=12)
        ttk.Spinbox(self.ctrl_panel,from_=6,to=128,textvariable=self.new_size,width=6).grid(row=0,column=1,sticky="w",padx=(4,0))
        ttk.Button(self.ctrl_panel,text="加",width=3,command=self._add_size).grid(row=0,column=2,padx=(4,0))
        ttk.Button(self.ctrl_panel,text="删选中",command=self._remove_size).grid(row=1,column=0,columnspan=3,sticky="we",pady=(4,0))

        mid.columnconfigure(0, weight=1)

        # 参数行
        opt = ttk.Frame(self.root, padding=8); opt.pack(fill="x")
        ttk.Label(opt,text="阈值:").grid(row=0,column=0,sticky="e")
        ttk.Scale(opt,from_=0,to=255,variable=self.threshold,command=lambda e:self._on_th()).grid(row=0,column=1,sticky="we")
        self.lbl_th = ttk.Label(opt,text=str(self.threshold.get())); self.lbl_th.grid(row=0,column=2,padx=(6,10))
        ttk.Label(opt,text="字间距:").grid(row=0,column=3,sticky="e")
        ttk.Spinbox(opt,from_=0,to=12,textvariable=self.spacing,width=6,command=self._refresh_preview).grid(row=0,column=4,sticky="w")
        ttk.Checkbutton(opt,text="分格背景",variable=self.tile_bg,command=self._refresh_preview).grid(row=0,column=5,padx=(16,6))
        ttk.Button(opt,text="背景1…",command=lambda:self._pick_bg(1)).grid(row=0,column=6)
        ttk.Button(opt,text="背景2…",command=lambda:self._pick_bg(2)).grid(row=0,column=7)
        opt.columnconfigure(1,weight=1)

        # 预览行
        prev = ttk.Frame(self.root, padding=8); prev.pack(fill="x")
        ttk.Label(prev,text="预览文本:").grid(row=0,column=0,sticky="w")
        ttk.Entry(prev,textvariable=self.sample_text).grid(row=0,column=1,sticky="we",padx=4)
        ttk.Label(prev,text="缩放:").grid(row=0,column=2,sticky="e",padx=(8,2))
        ttk.Scale(prev, from_=1, to=32, variable=self.zoom, command=self._on_zoom).grid(row=0,column=3,sticky="we")
        self.lbl_zoom = ttk.Label(prev,text="×%d"%int(self.zoom.get()))
        self.lbl_zoom.grid(row=0,column=4,padx=(6,10))
        ttk.Button(prev,text="刷新预览",command=self._refresh_preview).grid(row=0,column=5,padx=6)
        ttk.Button(prev,text="生成 BMF",command=self._generate_bmf).grid(row=0,column=6)
        prev.columnconfigure(1,weight=1)

        # 主画布
        self.canvas = tk.Canvas(self.root, bg="#111111", height=380, highlightthickness=0)
        self.canvas.pack(fill="both",expand=True,padx=8,pady=8)

    def _bind_events(self):
        self.size_list.bind("<<ListboxSelect>>", lambda e:(self._refresh_preview(), self._refresh_font_preview()))
        self.root.bind("<Configure>", lambda e: self._debounce_sync())
        self.side.bind("<Configure>", lambda e: self._debounce_sync())
        # 主画布交互
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>",  lambda e: self._on_wheel(e, linux=+1))
        self.canvas.bind("<Button-5>",  lambda e: self._on_wheel(e, linux=-1))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>",     self._on_drag)

    # ---------- 同步：高度 + 文本判断列宽（= side 宽 * 1.5） ----------
    def _debounce_sync(self):
        if self._sync_timer: return
        self._sync_timer = self.root.after(60, self._sync_metrics)

    def _sync_metrics(self):
        self._sync_timer = None
        try:
            self.root.update_idletasks()
            H = max(120, self.side.winfo_height())
            side_w = max(120, self.side.winfo_width())   # 绿色整块的实际宽度
            want_col0 = int(side_w * 1.5)                # 文本判断列像素宽 = 1.5 × 绿色块宽

            changed = False
            if H != self._last_h:
                self._last_h = H
                changed = True
                # 高度：不直接改控件 height，改父容器行 minsize，避免闪烁
                self.info.rowconfigure(0, minsize=H)
                # 文本判断 Text 的行数近似（行高≈16）
                lines = max(4, (H - 24) // 16)
                self.txt_snip.configure(height=lines)
                # 字体预览画布高度
                self.font_canvas.configure(height=max(60, H - 24))

            if want_col0 != self._last_side_w:
                self._last_side_w = want_col0
                changed = True
                # 固定文本判断列宽
                self.info.columnconfigure(0, minsize=want_col0)
                try:
                    self.lf_snip.configure(width=want_col0)
                    self.lf_snip.grid_propagate(False)  # 锁定像素宽
                except Exception:
                    pass
                # 预览列吃剩余
                self.info.columnconfigure(1, weight=1, minsize=100)

            if changed:
                self._refresh_font_preview()
        except Exception:
            pass

    # ---------- 交互 ----------
    def _on_press(self, e):
        self.canvas.scan_mark(e.x, e.y)
    def _on_drag(self, e):
        self.canvas.scan_dragto(e.x, e.y, gain=1)
    def _on_wheel(self, e, linux=None):
        delta = 1 if ((e.delta if linux is None else linux) > 0) else -1
        z = int(float(self.zoom.get()))
        z = max(1, min(32, z + delta))
        if z != int(float(self.zoom.get())):
            self.zoom.set(z)
            self.lbl_zoom.configure(text="×%d" % z)
            self._refresh_preview()
    def _on_zoom(self, val):
        try: z = int(float(val))
        except: z = 1
        z = max(1, z)
        if int(float(self.zoom.get())) != z:
            self.zoom.set(z)
        self.lbl_zoom.configure(text="×%d"%z)
        self._refresh_preview()
    def _on_th(self):
        self.lbl_th.configure(text=str(self.threshold.get()))
        self._refresh_preview()

    # ---------- 选择文件 ----------
    def _browse_font(self):
        p=filedialog.askopenfilename(title="选择字体",
            filetypes=[("Font","*.ttf *.otf *.ttc *.otc"),("All","*.*")])
        if p:
            self.font_path.set(p); self._load_font(); self._refresh_font_preview(); self._refresh_preview()
    def _browse_text(self):
        p=filedialog.askopenfilename(title="选择文本",
            filetypes=[("Text","*.txt *.py *.md"),("All","*.*")])
        if p:
            self.text_path.set(p); self._load_text(); self._refresh_preview()

    def _pick_bg(self, which=1):
        cur = self.bg1 if which==1 else self.bg2
        rgb = "#%02x%02x%02x"%cur
        c = colorchooser.askcolor(color=rgb,title=f"选择背景{which}")[0]
        if c:
            val=(int(c[0]),int(c[1]),int(c[2]))
            if which==1: self.bg1=val
            else: self.bg2=val
            self._refresh_preview()

    # ---------- 字号增删 ----------
    def _add_size(self):
        try: n=int(self.new_size.get())
        except: return
        if n<6 or n>128: return
        exists=set(self.size_list.get(0,tk.END))
        if str(n) not in exists:
            self.size_list.insert(tk.END,str(n))
        self.size_list.selection_clear(0, tk.END)
        self.size_list.selection_set(self.size_list.size()-1)
        self.size_list.activate(self.size_list.size()-1)
        self._refresh_font_preview()
        self._debounce_sync()
        self._refresh_preview()

    def _remove_size(self):
        sel=list(self.size_list.curselection())
        if not sel: return
        for i in reversed(sel):
            self.size_list.delete(i)
        if self.size_list.size()>0:
            self.size_list.selection_clear(0, tk.END)
            self.size_list.selection_set(self.size_list.size()-1)
            self.size_list.activate(self.size_list.size()-1)
        self._refresh_font_preview()
        self._debounce_sync()
        self._refresh_preview()

    # ---------- 资源 ----------
    def _safe_load_truetype(self, path, size):
        from PIL import ImageFont
        errs=[]; p=os.path.normpath(os.path.expanduser(path))
        try: return ImageFont.truetype(p,size,layout_engine=ImageFont.LAYOUT_BASIC),""
        except Exception as e: errs.append(repr(e))
        try: return ImageFont.truetype(p,size),""
        except Exception as e: errs.append(repr(e))
        try:
            if p.lower().endswith((".ttc",".otc")):
                for idx in range(4):
                    try: return ImageFont.truetype(p,size,index=idx),""
                    except Exception as ee: errs.append(f"ttc idx {idx}: {ee!r}")
        except Exception as e: errs.append(repr(e))
        return None, "\n".join(errs)

    def _load_font(self):
        self.font_cache.clear(); p=self.font_path.get()
        if not os.path.exists(os.path.expanduser(p)):
            messagebox.showerror("错误",f"字体文件不存在：\n{p}"); return
        for s in (8,16,32,48):
            f,_=self._safe_load_truetype(p,s)
            if f: self.font_cache[s]=f

    def _load_text(self):
        self.charset=""
        try:
            with open(self.text_path.get(),"r",encoding="utf-8",errors="ignore") as f:
                data=f.read()
            snippet_src = data.strip()
        except Exception:
            data="Hello, 世界! 0123456789 ABC abc"
            snippet_src = data
        self.txt_snip.configure(state="normal")
        self.txt_snip.delete("1.0","end")
        self.txt_snip.insert("1.0", snippet_src)
        self.txt_snip.configure(state="disabled")
        seen=set(); out=[]
        for ch in data:
            if ch=="\r": continue
            if ch not in seen: seen.add(ch); out.append(ch)
        self.charset="".join(out)

    # ---------- 字体预览（换行） ----------
    def _ensure_font(self,size):
        if size not in self.font_cache:
            f,_=self._safe_load_truetype(self.font_path.get(),size)
            if f is None and self.font_cache: f=next(iter(self.font_cache.values()))
            if f is None: raise RuntimeError("无法加载字体")
            self.font_cache[size]=f
        return self.font_cache[size]

    def _selected_size(self):
        try:
            sel = self.size_list.curselection()
            if sel: return int(self.size_list.get(sel[0]))
            vals = [int(self.size_list.get(i)) for i in range(self.size_list.size())]
            return max(vals) if vals else 16
        except:
            return 16

    def _wrap_by_width(self, text, font, max_width):
        if max_width <= 40: return [text]
        lines=[]; cur=""; tokens=[]; buf=""
        for ch in text:
            if ch.isspace():
                if buf: tokens.append(buf); buf=""
                tokens.append(ch)
            else:
                buf+=ch
        if buf: tokens.append(buf)
        def wid(s):
            try: return font.getlength(s)
            except: return len(s)*(font.size*0.6)
        for t in tokens:
            if wid(cur+t)<=max_width:
                cur+=t
            else:
                if wid(t)>max_width and len(t)>1:
                    for ch in t:
                        if wid(cur+ch)<=max_width: cur+=ch
                        else:
                            if cur: lines.append(cur); cur=ch
                            else:   lines.append(ch); cur=""
                else:
                    if cur: lines.append(cur); cur=t.strip()
                    else:   lines.append(t.strip()); cur=""
        if cur: lines.append(cur)
        return [ln.strip() for ln in lines if ln.strip()!=""][:6]

    def _refresh_font_preview(self):
        if not hasattr(self, "font_canvas") or self.font_canvas is None:
            return

        size = self._selected_size()
        fnt = self._ensure_font(size)
        demo = "AaBbCcDd 012345 @#%￥&*()中文测试：简体繁體仿宋"

        pad = 10
        W = max(200, self.font_canvas.winfo_width() or 600)

        lines = self._wrap_by_width(demo, fnt, W - pad * 2)
        line_h = int(size * 1.25)
        H = max(self.font_canvas.winfo_height(), pad * 2 + max(1, len(lines)) * line_h)

        img = Image.new("RGB", (W, H), (24, 24, 24))
        drw = ImageDraw.Draw(img)

        y = pad
        for ln in lines:
            if y + line_h + pad > H:
                break
            drw.text((pad, y), ln, font=fnt, fill=(255, 255, 255))
            y += line_h

        self._font_preview = ImageTk.PhotoImage(img)
        self.font_canvas.delete("all")
        self.font_canvas.create_image(0, 0, anchor="nw", image=self._font_preview)
        self.font_canvas.config(scrollregion=(0, 0, W, H))

    def _render_char_bitmap(self, ch, size, threshold=128):
        fnt = self._ensure_font(size)

        # 取得字形 bbox 与掩膜
        try:
            bbox = fnt.getbbox(ch, anchor=None)  # (x0, y0, x1, y1)
        except Exception:
            mask = fnt.getmask(ch, mode="L")
            bbox = mask.getbbox() if mask else (0, 0, 0, 0)

        # 空白/不可绘制字符（例如空格）
        if not bbox:
            adv = (size // 2) if is_ascii_halfwidth(ch) else size
            w = 0
            return Image.new("1", (w or 1, size), 0), w or 1, adv

        x0, y0, x1, y1 = bbox
        gw, gh = max(1, x1 - x0), max(1, y1 - y0)

        # 原始字形灰度图（不缩放）
        gimg = Image.new("L", (gw, gh), 0)
        ImageDraw.Draw(gimg).text((-x0, -y0), ch, font=fnt, fill=255)

        # 版面宽度：ASCII 半宽，否则全宽
        adv = (size // 2) if is_ascii_halfwidth(ch) else size

        # 目标画布（不缩放，只裁剪/居中）
        baseL = Image.new("L", (adv, size), 0)

        ascent, descent = fnt.getmetrics()
        baseline_y = size - descent
        oy = baseline_y + y0  # 基线对齐
        oy = max(0, min(oy, size - gh))  # 防越界

        # 水平放置：尽量居中；太宽则裁掉右侧
        if gw <= adv:
            ox = (adv - gw) // 2
            baseL.paste(gimg, (ox, oy))
        else:
            # 裁剪一部分（避免把笔画压瘪）
            left = (gw - adv) // 2
            crop = gimg.crop((left, 0, left + adv, gh))
            baseL.paste(crop, (0, oy))

        # 二值化为 1bpp
        img1 = baseL.point(lambda p: 255 if p >= threshold else 0, "1")

        # 返回：位图、实际位图宽、advance（排版前进宽）
        return img1, img1.size[0], adv

    @staticmethod
    def _bitpack_image_1bpp(img1):
        assert img1.mode=="1"
        w,h=img1.size; bw=(w+7)//8
        out=bytearray(bw*h); pix=img1.load(); idx=0
        for y in range(h):
            byte=0; bitpos=7
            for x in range(w):
                bit=1 if pix[x,y]!=0 else 0
                byte|=(bit<<bitpos); bitpos-=1
                if bitpos<0:
                    out[idx]=byte; idx+=1; byte=0; bitpos=7
            if bitpos!=7:
                out[idx]=byte; idx+=1
        return bytes(out)

    def _refresh_preview(self):
        if not hasattr(self,"canvas") or self.canvas is None: return
        text=(self.sample_text.get() or " ").replace("\r","")
        size=self._selected_size()
        space=max(0,int(self.spacing.get()))
        scale=max(1,int(float(self.zoom.get())))
        tiles=[]; advances=[]; widths=[]
        for ch in text:
            g,w,adv = self._render_char_bitmap(ch,size,self.threshold.get())
            tiles.append(g); widths.append(w); advances.append(adv)
        W = sum(advances) + space*(len(advances)-1); H = size
        if W<=0 or H<=0:
            self.canvas.delete("all"); return
        base = Image.new("RGB",(W,H), self.bg1)
        if self.tile_bg.get():
            x=0
            for i,adv in enumerate(advances):
                c=self.bg1 if (i%2==0) else self.bg2
                base.paste(c,(x,0,x+adv,H))
                x+=adv+space
        pen_x=0
        for t,adv,w in zip(tiles,advances,widths):
            cx=pen_x+(adv-w)//2
            fg=Image.new("RGB",(w,H),(255,255,255))
            base.paste(fg,(cx,0), t)
            pen_x+=adv+space
        show = base.resize((W*scale,H*scale), Image.NEAREST)
        self._photo = ImageTk.PhotoImage(show)
        self.canvas.delete("all")
        self.canvas.create_image(10,10,anchor="nw",image=self._photo)
        self.canvas.config(scrollregion=(0,0,W*scale+20,H*scale+20))

    # ---------- 导出 ----------
    def _collect_charset(self):
        chars=self.charset or self.sample_text.get()
        if " " not in chars: chars+=" "
        return chars
    def _all_sizes(self):
        try:
            return sorted({int(self.size_list.get(i)) for i in range(self.size_list.size())})
        except:
            return [16]

    def _generate_bmf(self):
        sizes = self._all_sizes()
        if not sizes:
            messagebox.showwarning("提示","请在字号列表中至少保留一个尺寸。")
            return
        if not os.path.exists(self.font_path.get()):
            messagebox.showerror("错误","字体文件不存在。")
            return

        path = filedialog.asksaveasfilename(
            title="保存 BMF v3 (索引版N, 绝对偏移)",
            defaultextension=".bmf",
            filetypes=[("BMF font","*.bmf"),("All","*.*")]
        )
        if not path:
            return

        try:
            charset = self._collect_charset()

            # ---------- 预生成所有字形 ----------
            per_size_codes   = []  # [ [codes...], ... ]
            per_size_blobs   = []  # [ [blob bytes...], ... ]
            per_size_offsets = []  # [ [offset-in-size-block...], ... ]
            per_size_N       = []  # [ N, ... ]

            for size in sizes:
                codes, blobs, offsets = [], [], []
                cursor = 0
                for ch in charset:
                    if ch == "\n":
                        continue
                    g, w, adv = self._render_char_bitmap(ch, size, self.threshold.get())
                    blob = self._bitpack_image_1bpp(g)

                    codes.append(ord(ch))
                    blobs.append(blob)
                    offsets.append(cursor)   # 先记录“相对本字号数据块起点”的偏移
                    cursor += len(blob)

                per_size_codes.append(codes)
                per_size_blobs.append(blobs)
                per_size_offsets.append(offsets)
                per_size_N.append(len(codes))

            # ---------- 计算 IndexEnd（数据区起点，绝对文件偏移） ----------
            header_size = 8   # <4sBBH> = "BMF3", major, minor, size_count
            index_fixed = 4   # IndexEnd : uint32
            per_size_index_bytes = 0
            for N in per_size_N:
                # Size:uint16 + N:uint16 + Codes(N*uint32) + Offsets(N*uint32)
                per_size_index_bytes += 2 + 2 + (N * 4) + (N * 4)
            index_end = header_size + index_fixed + per_size_index_bytes  # 绝对文件偏移

            # ---------- 把偏移变成“文件绝对偏移” ----------
            # 数据区的布局：按 sizes 顺序，把每个 size 的所有 blob 依次拼接。
            running = 0  # 已经写入的数据长度（累加前面所有字号的数据区字节数）
            absolute_offsets = []  # [ [abs_offs...], ... ]
            for s_idx, offsets in enumerate(per_size_offsets):
                # 用普通 for 循环，避免一些环境不支持列表推导的问题
                abs_offs = []
                for o in offsets:
                    # 绝对偏移 = 文件数据区起点 + 前面字号数据区长度 + 本字号内相对偏移
                    abs_offs.append(index_end + running + o)
                absolute_offsets.append(abs_offs)
                # 更新 running：本字号数据区长度 = 所有字形 blob 的长度和
                size_data_len = 0
                for b in per_size_blobs[s_idx]:
                    size_data_len += len(b)
                running += size_data_len

            # ---------- 写文件 ----------
            with open(path, "wb") as f:
                # 头：BMF3, major=3, minor=1(索引版), size_count
                f.write(struct.pack("<4sBBH", b"BMF3", 3, 1, len(sizes)))

                # 写 IndexEnd（数据区起点，绝对文件偏移）
                f.write(struct.pack("<I", index_end))

                # 写各字号的索引块：Size:uint16, N:uint16, Codes[N]:uint32*, Offsets[N]:uint32*
                for s_idx, size in enumerate(sizes):
                    codes = per_size_codes[s_idx]
                    offs  = absolute_offsets[s_idx]
                    N     = per_size_N[s_idx]

                    f.write(struct.pack("<HH", size, N))
                    if N:
                        f.write(struct.pack("<" + "I"*N, *codes))
                        f.write(struct.pack("<" + "I"*N, *offs))

                # 写数据区：按 sizes 顺序串联写出所有 blob
                for s_idx in range(len(sizes)):
                    for blob in per_size_blobs[s_idx]:
                        f.write(blob)

            messagebox.showinfo("成功", f"已生成（索引版N, 绝对偏移）：{path}")

        except Exception as e:
            messagebox.showerror("失败", f"生成 BMF 失败：\n{e}")

if __name__ == "__main__":
    root = tk.Tk()
    app  = BMFGeneratorGUI(root)
    root.mainloop()


# # 之前：
# # if ord(字符) < 128:
# #     self.char[字号][字符]=f.read(字号*字号//8//2)
# # else:
# #     self.char[字号][字符]=f.read(字号*字号//8)
#
# # 改成：
# w = (字号 // 2) if (ord(字符) < 128) else 字号
# bpr = (w + 7) // 8            # 每行按字节对齐
# read_len = bpr * 字号         # 总长度
# self.char[字号][字符] = f.read(read_len)

# 之前
# 无缓存
# for byte in self.char[size][字]:
#     for bit in range(8):
#         if byte & (1 << (7 - bit)):
#             self.char_buf.extend(字体色)
#         else:
#             self.char_buf.extend(背景色)
# if 缓存:
#     self.char_缓存[key] = bytes(self.char_buf[0 : w * size * len(字体色)])
# self.write_data_bytes(self.char_缓存[key])

# 改成这样
# # 无缓存（逐行逐列展开，按 w 丢弃每行末尾的 padding）
# 点阵 = self.char[size][字]
# h = size
# bpr = len(点阵) // h            # 每行实际存了多少字节（含 padding）
# # 若你确认生成器是 MSB→LSB 打包，就用 (7 - (col & 7))；若恰好反了，把 7- 改成直接 (col & 7)。
# for row in range(h):
#     base = row * bpr
#     for col in range(w):        # 只取这一行的前 w 个有效像素
#         byte = 点阵[base + (col >> 3)]
#         mask = 1 << (7 - (col & 7))  # MSB-first
#         if byte & mask:
#             self.char_buf.extend(字体色)
#         else:
#             self.char_buf.extend(背景色)
#
# if 缓存:
#     self.char_缓存[key] = bytes(self.char_buf)  # 不再需要“整体切片”
# self.write_data_bytes(self.char_缓存[key])