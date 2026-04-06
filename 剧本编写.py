import os
import sys
import time
import uuid
import difflib
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog, messagebox, simpledialog

# 可选PDF支持
try:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import inch
    PDF_AVAILABLE = True
except Exception:
    PDF_AVAILABLE = False

# XML转义
import xml.sax.saxutils as xmlutils


class NewScriptDialog(simpledialog.Dialog):
    def body(self, master):
        ttk.Label(master, text="片名:").grid(row=0, column=0, sticky="e", padx=6, pady=6)
        ttk.Label(master, text="作者:").grid(row=1, column=0, sticky="e", padx=6, pady=6)
        ttk.Label(master, text="日期:").grid(row=2, column=0, sticky="e", padx=6, pady=6)

        self.title_var = tk.StringVar(value="未命名剧本")
        self.author_var = tk.StringVar(value=os.getlogin() if hasattr(os, "getlogin") else "")
        self.date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))

        e1 = ttk.Entry(master, textvariable=self.title_var, width=36)
        e2 = ttk.Entry(master, textvariable=self.author_var, width=36)
        e3 = ttk.Entry(master, textvariable=self.date_var, width=36)
        e1.grid(row=0, column=1, padx=6, pady=6)
        e2.grid(row=1, column=1, padx=6, pady=6)
        e3.grid(row=2, column=1, padx=6, pady=6)
        return e1

    def apply(self):
        self.result = {
            "title": self.title_var.get().strip(),
            "author": self.author_var.get().strip(),
            "date": self.date_var.get().strip(),
        }


class ScriptWriterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("剧本写作 ScriptWriter")
        self.root.geometry("1200x780")
        self.filepath = None
        self.dark_mode = True
        self.last_saved_text = ""
        self.autosave_interval_ms = 10000

        # 数据结构
        self.character_names = set()
        self.character_counts = {}   # name -> lines count
        self.snapshots = []          # list of dict{time, name, content}
        self.scene_summaries = {}    # scene line index -> summary text

        self._build_ui()
        self._bind_shortcuts()
        self._apply_theme()
        self._start_autosave()
        self._refresh_scene_list()
        self._rebuild_character_stats()
        self._update_status()

        # 自动补全弹窗
        self.ac_popup = None

    # ---------- UI ----------
    def _build_ui(self):
        # 菜单
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="新建 (Ctrl+N)", command=self.new_file)
        file_menu.add_command(label="打开 (Ctrl+O)", command=self.open_file)
        file_menu.add_separator()
        file_menu.add_command(label="保存 (Ctrl+S)", command=self.save_file)
        file_menu.add_command(label="另存为 (Ctrl+Shift+S)", command=self.save_file_as)
        file_menu.add_separator()
        file_menu.add_command(label="导出 TXT", command=self.export_txt)
        if PDF_AVAILABLE:
            file_menu.add_command(label="导出 PDF", command=self.export_pdf)
        else:
            file_menu.add_command(label="导出 PDF（需安装reportlab）", state="disabled")
        file_menu.add_command(label="导出 FDX (Final Draft)", command=self.export_fdx)
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self.exit_app)

        version_menu = tk.Menu(menubar, tearoff=False)
        version_menu.add_command(label="保存快照", command=self.save_snapshot)
        version_menu.add_command(label="查看/管理快照", command=self.show_versions_tab)
        version_menu.add_command(label="对比当前与最新快照", command=self.diff_with_latest)

        menubar.add_cascade(label="文件", menu=file_menu)
        menubar.add_cascade(label="版本", menu=version_menu)

        # 顶部工具栏
        toolbar = ttk.Frame(self.root)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=6, pady=4)

        ttk.Button(toolbar, text="场景", command=lambda: self.apply_format("scene")).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="动作", command=lambda: self.apply_format("action")).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="人物", command=lambda: self.apply_format("character")).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="对白", command=lambda: self.apply_format("dialogue")).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="括注", command=lambda: self.apply_format("parenthetical")).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="转场", command=lambda: self.apply_format("transition")).pack(side=tk.LEFT, padx=2)

        ttk.Separator(toolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        ttk.Label(toolbar, text="时间点:").pack(side=tk.LEFT)
        self.time_combo = ttk.Combobox(toolbar, width=10, state="readonly",
                                       values=["DAY", "NIGHT", "MORNING", "EVENING", "LATER", "CONTINUOUS"])
        self.time_combo.set("DAY")
        self.time_combo.pack(side=tk.LEFT, padx=4)

        ttk.Label(toolbar, text="转场:").pack(side=tk.LEFT)
        self.trans_combo = ttk.Combobox(toolbar, width=12, state="readonly",
                                        values=["CUT TO:", "DISSOLVE TO:", "FADE IN:", "FADE OUT:", "SMASH CUT TO:"])
        self.trans_combo.set("CUT TO:")
        self.trans_combo.pack(side=tk.LEFT, padx=4)

        ttk.Separator(toolbar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)
        ttk.Button(toolbar, text="导出TXT", command=self.export_txt).pack(side=tk.LEFT, padx=2)
        if PDF_AVAILABLE:
            ttk.Button(toolbar, text="导出PDF", command=self.export_pdf).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="导出FDX", command=self.export_fdx).pack(side=tk.LEFT, padx=2)

        # 主分割
        main = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        main.pack(fill=tk.BOTH, expand=True)

        # 左侧：场景 + 角色
        left = ttk.Notebook(main, width=280)
        left.pack_propagate(False)

        # 场景页
        scene_page = ttk.Frame(left)
        ttk.Label(scene_page, text="场景列表（双击跳转）").pack(anchor="w", padx=8, pady=(8, 4))
        self.scene_list = tk.Listbox(scene_page)
        self.scene_list.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.scene_list.bind("<Double-Button-1>", self.on_scene_jump)
        left.add(scene_page, text="场景")

        # 角色页
        char_page = ttk.Frame(left)
        top_row = ttk.Frame(char_page)
        top_row.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(top_row, text="添加角色", command=self.add_character).pack(side=tk.LEFT)
        ttk.Button(top_row, text="刷新统计", command=self._rebuild_character_stats).pack(side=tk.LEFT, padx=6)
        self.char_tree = ttk.Treeview(char_page, columns=("lines",), show="headings", height=12)
        self.char_tree.heading("lines", text="台词数")
        self.char_tree.column("lines", width=80, anchor="center")
        self.char_tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        left.add(char_page, text="角色")

        main.add(left, weight=0)

        # 右侧：编辑器 + 下方面板
        right = ttk.Panedwindow(main, orient=tk.VERTICAL)

        # 编辑器
        editor_frame = ttk.Frame(right)
        self.ruler = ttk.Label(editor_frame, anchor="w")
        self.ruler.pack(fill=tk.X, padx=8, pady=(8, 2))
        text_frame = ttk.Frame(editor_frame)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.text = tk.Text(text_frame, wrap="word", undo=True, font=("Consolas", 12), tabs=("1c", "2c", "3c", "4c"))
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        yscroll = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.text.yview)
        yscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.text.config(yscrollcommand=yscroll.set)

        # 标签
        self.text.tag_configure("scene", foreground="#FFD166", font=("Consolas", 12, "bold"))
        self.text.tag_configure("action", foreground="#E0E0E0", lmargin1=10, lmargin2=10)
        self.text.tag_configure("character", foreground="#06D6A0", font=("Consolas", 12, "bold"), lmargin1=220, lmargin2=220)
        self.text.tag_configure("dialogue", foreground="#FFFFFF", lmargin1=120, lmargin2=120)
        self.text.tag_configure("parenthetical", foreground="#A0AEC0", font=("Consolas", 12, "italic"), lmargin1=100, lmargin2=100)
        self.text.tag_configure("transition", foreground="#EF476F", font=("Consolas", 12, "bold"), justify="right", rmargin=20)

        # 下面 Notebook：卡片/版本
        bottom_book = ttk.Notebook(right)

        # 卡片页
        card_page = ttk.Frame(bottom_book)
        ttk.Label(card_page, text="场景卡片（拖拽排序后点“应用排序到正文”）").pack(anchor="w", padx=8, pady=(8, 4))
        self.card_list = tk.Listbox(card_page, selectmode=tk.SINGLE)
        self.card_list.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))
        # 拖拽
        self.card_list.bind("<Button-1>", self._card_drag_start)
        self.card_list.bind("<B1-Motion>", self._card_drag_motion)
        self.card_list.bind("<ButtonRelease-1>", self._card_drag_drop)
        # 摘要编辑
        form = ttk.Frame(card_page)
        form.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(form, text="摘要:").pack(side=tk.LEFT)
        self.summary_var = tk.StringVar()
        self.summary_entry = ttk.Entry(form, textvariable=self.summary_var)
        self.summary_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(form, text="保存摘要", command=self.save_card_summary).pack(side=tk.LEFT, padx=6)
        ttk.Button(form, text="应用排序到正文", command=self.apply_card_order_to_text).pack(side=tk.LEFT)
        self.card_list.bind("<<ListboxSelect>>", self.on_card_select)
        bottom_book.add(card_page, text="卡片")

        # 版本页
        ver_page = ttk.Frame(bottom_book)
        btns = ttk.Frame(ver_page); btns.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(btns, text="保存快照", command=self.save_snapshot).pack(side=tk.LEFT)
        ttk.Button(btns, text="对比当前与选中", command=self.diff_with_selected).pack(side=tk.LEFT, padx=6)
        ttk.Button(btns, text="恢复到选中", command=self.restore_selected_snapshot).pack(side=tk.LEFT, padx=6)
        ttk.Button(btns, text="导出选中为TXT", command=self.export_selected_snapshot).pack(side=tk.LEFT, padx=6)
        self.ver_tree = ttk.Treeview(ver_page, columns=("time", "name"), show="headings", height=8)
        self.ver_tree.heading("time", text="时间")
        self.ver_tree.heading("name", text="名称")
        self.ver_tree.column("time", width=180)
        self.ver_tree.column("name", width=240)
        self.ver_tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        bottom_book.add(ver_page, text="版本")

        right.add(editor_frame, weight=3)
        right.add(bottom_book, weight=1)
        main.add(right, weight=1)

        # 底部状态栏
        status_frame = ttk.Frame(self.root)
        status_frame.pack(side=tk.BOTTOM, fill=tk.X)
        self.status = ttk.Label(status_frame, text="就绪", anchor="w")
        self.status.pack(side=tk.LEFT, padx=8, pady=4)

        # 事件
        self.text.bind("<<Modified>>", self.on_text_modified)
        self.text.bind("<KeyRelease>", self.on_key_release)

    def _bind_shortcuts(self):
        self.root.bind("<Control-n>", lambda e: self.new_file())
        self.root.bind("<Control-o>", lambda e: self.open_file())
        self.root.bind("<Control-s>", lambda e: self.save_file())
        self.root.bind("<Control-S>", lambda e: self.save_file_as())
        self.root.bind("<F2>", lambda e: self.toggle_theme())

        self.root.bind("<Control-1>", lambda e: self.apply_format("scene"))
        self.root.bind("<Control-2>", lambda e: self.apply_format("action"))
        self.root.bind("<Control-3>", lambda e: self.apply_format("character"))
        self.root.bind("<Control-4>", lambda e: self.apply_format("dialogue"))
        self.root.bind("<Control-5>", lambda e: self.apply_format("parenthetical"))
        self.root.bind("<Control-6>", lambda e: self.apply_format("transition"))

        # 人物名自动补全
        self.root.bind("<Control-space>", lambda e: self.trigger_autocomplete())

    # ---------- 主题 ----------
    def _apply_theme(self):
        style = ttk.Style()
        if self.dark_mode:
            bg = "#1F2937"; fg = "#E5E7EB"
            style.theme_use("clam")
            style.configure(".", background=bg, foreground=fg)
            style.configure("TButton", background="#374151")
            style.configure("TLabel", background=bg, foreground=fg)
            style.configure("TFrame", background=bg)
            style.configure("TMenubutton", background=bg, foreground=fg)
            style.configure("TNotebook", background=bg)
            style.configure("TNotebook.Tab", background="#374151", foreground=fg)
            style.map("TButton", background=[("active", "#4B5563")])
            self.text.config(bg="#111827", fg="#E5E7EB", insertbackground="#93C5FD")
            self.scene_list.config(bg="#111827", fg="#E5E7EB", selectbackground="#2563EB")
            self.card_list.config(bg="#111827", fg="#E5E7EB", selectbackground="#2563EB")
        else:
            style.theme_use("default")
            self.text.config(bg="white", fg="black", insertbackground="black")
            self.scene_list.config(bg="white", fg="black", selectbackground="#2563EB")
            self.card_list.config(bg="white", fg="black", selectbackground="#2563EB")

        self.ruler.config(text="提示：Ctrl+1 场景, Ctrl+3 人物, Ctrl+4 对白, Ctrl+Space 人物自动补全, F2 切换主题")

    def toggle_theme(self):
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    # ---------- 工具 ----------
    def _get_current_line_range(self):
        index = self.text.index("insert")
        line = index.split('.')[0]
        return f"{line}.0", f"{line}.end"

    def _replace_line_text(self, new_text):
        start, end = self._get_current_line_range()
        self.text.delete(start, end)
        self.text.insert(start, new_text)

    def _clear_line_tags(self, start, end):
        for tag in ("scene", "action", "character", "dialogue", "parenthetical", "transition"):
            self.text.tag_remove(tag, start, end)

    # ---------- 格式 ----------
    def apply_format(self, kind):
        start, end = self._get_current_line_range()
        line = self.text.get(start, end).rstrip()
        self._clear_line_tags(start, end)

        if kind == "scene":
            if not line.strip():
                line = "INT. 地点 - " + self.time_combo.get()
            # 如果没有 INT/EXT/EST，加 INT.
            if not (line.upper().startswith(("INT.", "EXT.", "EST."))):
                line = "INT. " + line
            # 简单将尾部改为选中时间点
            parts = line.split("-")
            if len(parts) >= 1:
                line = parts[0].strip() + " - " + self.time_combo.get()
            line = line.upper()
            self._replace_line_text(line)
            self.text.tag_add("scene", start, f"{start}+{len(line)}c")

        elif kind == "action":
            if not line.strip():
                line = "（动作/描述）"
            self._replace_line_text(line)
            self.text.tag_add("action", start, f"{start}+{len(line)}c")

        elif kind == "character":
            if not line.strip():
                line = "角色名"
            line = line.upper()
            self._replace_line_text(line)
            self.text.tag_add("character", start, f"{start}+{len(line)}c")
            self.character_names.add(line.strip())
            # 自动下一行对白
            next_line = f"{int(start.split('.')[0]) + 1}.0"
            if self.text.get(next_line, f"{next_line} lineend").strip() == "":
                self.text.mark_set("insert", next_line)

        elif kind == "dialogue":
            if not line.strip():
                line = "对白内容……"
            self._replace_line_text(line)
            self.text.tag_add("dialogue", start, f"{start}+{len(line)}c")

        elif kind == "parenthetical":
            core = line.strip() or "（小声）"
            if not (core.startswith("(") or core.startswith("（")):
                core = f"（{core}）"
            self._replace_line_text(core)
            self.text.tag_add("parenthetical", start, f"{start}+{len(core)}c")

        elif kind == "transition":
            text = self.trans_combo.get() or "CUT TO:"
            line = text.upper()
            if not line.endswith(":"): line += ":"
            self._replace_line_text(line)
            self.text.tag_add("transition", start, f"{start}+{len(line)}c")

        self._refresh_scene_list()
        self._rebuild_character_stats()
        self._refresh_cards()
        self._update_status()

    # ---------- 自动补全（人物） ----------
    def trigger_autocomplete(self):
        start, end = self._get_current_line_range()
        line = self.text.get(start, end).strip()
        if not line: return
        # 仅当当前行倾向人物名（大写且非INT/EXT开头）
        if not line.isupper() or line.startswith(("INT.", "EXT.", "EST.")):
            return
        candidates = sorted([n for n in self.character_names if n.startswith(line)])
        if not candidates:
            return
        self._show_ac_popup(candidates, start, end)

    def _show_ac_popup(self, items, start, end):
        # 关闭旧的
        if self.ac_popup and tk.Toplevel.winfo_exists(self.ac_popup):
            self.ac_popup.destroy()

        self.ac_popup = tk.Toplevel(self.root)
        self.ac_popup.overrideredirect(True)
        self.ac_popup.attributes("-topmost", True)

        x, y, _, _ = self.text.bbox("insert") or (0, 0, 0, 0)
        absx = self.text.winfo_rootx() + x
        absy = self.text.winfo_rooty() + y + 20
        self.ac_popup.geometry(f"+{absx}+{absy}")

        lb = tk.Listbox(self.ac_popup)
        for it in items:
            lb.insert(tk.END, it)
        lb.pack()
        lb.focus_set()

        def confirm(event=None):
            sel = lb.get(tk.ACTIVE)
            self.text.delete(start, end)
            self.text.insert(start, sel)
            self.text.tag_add("character", start, f"{start}+{len(sel)}c")
            self.character_names.add(sel)
            self.ac_popup.destroy()
            self._rebuild_character_stats()

        def cancel(event=None):
            self.ac_popup.destroy()

        lb.bind("<Return>", confirm)
        lb.bind("<Escape>", cancel)

    # ---------- 文件 ----------
    def new_file(self):
        if not self._confirm_discard_changes():
            return
        dlg = NewScriptDialog(self.root, title="新建剧本")
        meta = dlg.result or {"title": "未命名剧本", "author": "", "date": datetime.now().strftime("%Y-%m-%d")}
        title = meta["title"]; author = meta["author"]; date = meta["date"]
        title_page = f"""{title}

Written by
{author}

{date}

"""
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", title_page + "\nINT. 地点 - DAY\n\n")
        # 标题页不加标签，由格式化时添加
        self.filepath = None
        self.root.title("剧本写作 ScriptWriter - 未命名")
        self.last_saved_text = self.text.get("1.0", tk.END)
        self._refresh_scene_list()
        self._refresh_cards()
        self._rebuild_character_stats()
        self._update_status()

    def open_file(self):
        if not self._confirm_discard_changes():
            return
        path = filedialog.askopenfilename(filetypes=[("Fountain/Text", "*.fountain *.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", content)
            self.filepath = path
            self.root.title(f"剧本写作 ScriptWriter - {os.path.basename(path)}")
            self.last_saved_text = content
            self._refresh_scene_list()
            self._refresh_cards()
            self._rebuild_character_stats()
            self._update_status()
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    def save_file(self):
        if not self.filepath:
            return self.save_file_as()
        try:
            content = self.text.get("1.0", tk.END)
            with open(self.filepath, "w", encoding="utf-8") as f:
                f.write(content)
            self.last_saved_text = content
            self._update_status("已保存")
        except Exception as e:
            messagebox.showerror("保存失败", str(e))

    def save_file_as(self):
        path = filedialog.asksaveasfilename(defaultextension=".fountain",
                                            filetypes=[("Fountain", "*.fountain"), ("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        self.filepath = path
        self.root.title(f"剧本写作 ScriptWriter - {os.path.basename(path)}")
        self.save_file()

    def export_txt(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("文本文件", "*.txt")])
        if not path:
            return
        try:
            content = self.text.get("1.0", tk.END)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self._update_status("已导出TXT")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def export_pdf(self):
        if not PDF_AVAILABLE:
            messagebox.showinfo("提示", "请先安装 reportlab: pip install reportlab")
            return
        path = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF 文件", "*.pdf")])
        if not path:
            return
        try:
            c = canvas.Canvas(path, pagesize=LETTER)
            width, height = LETTER
            x_left = 1.0 * inch
            y = height - 1.0 * inch
            line_height = 14

            num_lines = int(self.text.index("end-1c").split(".")[0])
            for i in range(1, num_lines + 1):
                start = f"{i}.0"; end = f"{i}.end"
                text_line = self.text.get(start, end).rstrip()

                # 获取标签
                tag = self._get_line_tag(i)

                indent = 0
                if tag == "scene":
                    c.setFont("Helvetica-Bold", 12); text_line = text_line.upper()
                elif tag == "action":
                    c.setFont("Helvetica", 11); indent = 10
                elif tag == "character":
                    c.setFont("Helvetica-Bold", 11); indent = 150; text_line = text_line.upper()
                elif tag == "dialogue":
                    c.setFont("Helvetica", 11); indent = 80
                elif tag == "parenthetical":
                    c.setFont("Helvetica-Oblique", 11); indent = 70
                elif tag == "transition":
                    c.setFont("Helvetica-Bold", 11); indent = 300
                else:
                    c.setFont("Helvetica", 11)

                if y < 1.0 * inch:
                    c.showPage(); c.setFont("Helvetica", 11); y = height - 1.0 * inch

                if tag == "transition":
                    c.drawRightString(width - 1.0 * inch, y, text_line)
                else:
                    c.drawString(x_left + indent, y, text_line)
                y -= line_height

            c.save()
            self._update_status("已导出PDF")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def export_fdx(self):
        path = filedialog.asksaveasfilename(defaultextension=".fdx", filetypes=[("Final Draft FDX", "*.fdx")])
        if not path:
            return
        try:
            lines = []
            num_lines = int(self.text.index("end-1c").split(".")[0])
            for i in range(1, num_lines + 1):
                start = f"{i}.0"; end = f"{i}.end"
                text_line = self.text.get(start, end).rstrip()
                tag = self._get_line_tag(i)
                if not text_line and not tag:
                    continue
                lines.append((tag, text_line))

            # 构造 FDX（简化版）
            xml = []
            xml.append('<?xml version="1.0" encoding="UTF-8"?>')
            xml.append('<FinalDraft DocumentType="Script" Version="1">')
            xml.append('<Content>')
            type_map = {
                "scene": "Scene Heading",
                "action": "Action",
                "character": "Character",
                "dialogue": "Dialogue",
                "parenthetical": "Parenthetical",
                "transition": "Transition",
                None: "Action",
            }
            for tag, txt in lines:
                ptype = type_map.get(tag, "Action")
                xml.append(f'<Paragraph Type="{ptype}" Number="{uuid.uuid4()}">')
                xml.append(f'  <Text>{xmlutils.escape(txt)}</Text>')
                xml.append('</Paragraph>')
            xml.append('</Content>')
            xml.append('</FinalDraft>')
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(xml))
            self._update_status("已导出FDX")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    # ---------- 快照/版本 ----------
    def save_snapshot(self):
        name = simpledialog.askstring("保存快照", "为快照命名：", initialvalue=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if not name:
            return
        content = self.text.get("1.0", tk.END)
        snap = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "name": name, "content": content}
        self.snapshots.append(snap)
        self._refresh_versions_tab()
        self._update_status("已保存快照")

    def _refresh_versions_tab(self):
        for i in self.ver_tree.get_children():
            self.ver_tree.delete(i)
        for idx, s in enumerate(self.snapshots):
            self.ver_tree.insert("", tk.END, iid=str(idx), values=(s["time"], s["name"]))

    def show_versions_tab(self):
        # 切到版本页
        nb = self.ver_tree.master.master  # Notebook
        nb.select(self.ver_tree.master)

    def diff_with_latest(self):
        if not self.snapshots:
            messagebox.showinfo("提示", "暂无快照")
            return
        self._show_diff(self.snapshots[-1]["content"], self.text.get("1.0", tk.END), title="当前 vs 最新快照")

    def diff_with_selected(self):
        sel = self.ver_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先选择一个快照")
            return
        snap = self.snapshots[int(sel[0])]
        self._show_diff(snap["content"], self.text.get("1.0", tk.END),
                        title=f"当前 vs 快照[{snap['time']} - {snap['name']}]")

    def _show_diff(self, a, b, title="差异对比"):
        diff = difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="")
        win = tk.Toplevel(self.root); win.title(title); win.geometry("900x600")
        t = tk.Text(win, wrap="none")
        t.pack(fill=tk.BOTH, expand=True)
        t.insert("1.0", "\n".join(diff))
        t.config(state="disabled")

    def restore_selected_snapshot(self):
        sel = self.ver_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先选择一个快照")
            return
        idx = int(sel[0])
        if messagebox.askyesno("确认", "确定用所选快照覆盖当前内容？"):
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", self.snapshots[idx]["content"])
            self._refresh_scene_list()
            self._refresh_cards()
            self._rebuild_character_stats()
            self._update_status("已恢复快照")

    def export_selected_snapshot(self):
        sel = self.ver_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先选择一个快照")
            return
        idx = int(sel[0])
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("文本文件", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.snapshots[idx]["content"])
        self._update_status("已导出快照TXT")

    # ---------- 场景/卡片 ----------
    def _get_line_tag(self, line_no: int):
        start = f"{line_no}.0"; end = f"{line_no}.end"
        for t in ("scene", "character", "dialogue", "parenthetical", "transition", "action"):
            if self.text.tag_nextrange(t, start, end):
                return t
        # 兜底：基于内容推断场景
        content = self.text.get(start, end).strip()
        if content.upper().startswith(("INT.", "EXT.", "EST.")):
            return "scene"
        return None

    def _parse_scenes(self):
        # 返回列表：[{start_line,end_line, title}]
        num = int(self.text.index("end-1c").split(".")[0])
        scenes = []
        cur = None
        for i in range(1, num + 1):
            tag = self._get_line_tag(i)
            line = self.text.get(f"{i}.0", f"{i}.end").strip()
            if tag == "scene":
                if cur:
                    cur["end_line"] = i - 1
                    scenes.append(cur)
                cur = {"start_line": i, "end_line": i, "title": line}
        if cur:
            cur["end_line"] = num
            scenes.append(cur)
        return scenes

    def _refresh_scene_list(self):
        self.scene_list.delete(0, tk.END)
        scenes = self._parse_scenes()
        for s in scenes:
            title = s["title"]
            short = (title[:40] + "...") if len(title) > 43 else title
            self.scene_list.insert(tk.END, f"[{s['start_line']}] {short}")

    def on_scene_jump(self, event=None):
        sel = self.scene_list.curselection()
        if not sel:
            return
        line_no = self.scene_list.get(sel[0]).split("]")[0].strip("[")
        try:
            line_no = int(line_no)
            idx = f"{line_no}.0"
            self.text.see(idx)
            self.text.mark_set("insert", idx)
            self.text.focus_set()
        except Exception:
            pass

    # 卡片面板
    def _refresh_cards(self):
        self.card_list.delete(0, tk.END)
        self._cards_cache = self._parse_scenes()
        for s in self._cards_cache:
            title = s["title"]
            idx = s["start_line"]
            summary = self.scene_summaries.get(idx, "")
            show = f"[{idx}] {title}" + (f"  — {summary}" if summary else "")
            self.card_list.insert(tk.END, show)

    def on_card_select(self, event=None):
        sel = self.card_list.curselection()
        if not sel:
            return
        card = self._cards_cache[sel[0]]
        idx = card["start_line"]
        self.summary_var.set(self.scene_summaries.get(idx, ""))

    def save_card_summary(self):
        sel = self.card_list.curselection()
        if not sel:
            return
        card = self._cards_cache[sel[0]]
        idx = card["start_line"]
        self.scene_summaries[idx] = self.summary_var.get().strip()
        self._refresh_cards()
        self._update_status("已保存摘要")

    # 拖拽排序
    def _card_drag_start(self, event):
        self._drag_index = self.card_list.nearest(event.y)

    def _card_drag_motion(self, event):
        idx = self.card_list.nearest(event.y)
        if idx != getattr(self, "_drag_index", None):
            item = self.card_list.get(self._drag_index)
            self.card_list.delete(self._drag_index)
            self.card_list.insert(idx, item)
            self._cards_cache.insert(idx, self._cards_cache.pop(self._drag_index))
            self._drag_index = idx

    def _card_drag_drop(self, event):
        pass  # 排序已体现在 _cards_cache 中，点击“应用排序到正文”才真正修改正文

    def apply_card_order_to_text(self):
        scenes = self._cards_cache
        if not scenes:
            return
        # 将正文重排为 scenes 顺序
        content = self.text.get("1.0", tk.END)
        blocks = []
        for s in self._parse_scenes():
            block_text = self.text.get(f"{s['start_line']}.0", f"{s['end_line']}.end") + "\n"
            blocks.append(((s["start_line"], s["end_line"]), block_text))

        # 以原场景顺序映射到文本块
        orig_map = {(start, end): text for (start, end), text in blocks}

        new_text_parts = []
        for s in scenes:
            # 找到与该标题相同的原块（以标题匹配作为稳妥）
            match = None
            for (start, end), text in orig_map.items():
                first_line = text.splitlines()[0].strip() if text.strip() else ""
                if first_line == s["title"]:
                    match = ((start, end), text); break
            if match:
                new_text_parts.append(match[1])

        # 如果无法匹配全部，放弃
        if len(new_text_parts) != len(scenes):
            messagebox.showwarning("提示", "部分场景匹配失败，未应用排序。请确认场景标题未修改。")
            return

        # 替换正文场景区域（保留标题页等非场景开头内容）
        first_scene = scenes[0]["start_line"]
        prefix = self.text.get("1.0", f"{first_scene}.0")
        new_content = prefix + "\n".join([t.rstrip() for t in new_text_parts]) + "\n"
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", new_content)
        self._refresh_scene_list()
        self._refresh_cards()
        self._update_status("已应用排序")

    # ---------- 角色 ----------
    def add_character(self):
        name = simpledialog.askstring("添加角色", "角色名（自动转为大写）")
        if not name:
            return
        name = name.strip().upper()
        self.character_names.add(name)
        self._rebuild_character_stats()
        self._update_status("已添加角色")

    def _rebuild_character_stats(self):
        # 简单规则：有 "character" 标签的行计数
        self.character_counts = {}
        num = int(self.text.index("end-1c").split(".")[0])
        for i in range(1, num + 1):
            if self._get_line_tag(i) == "character":
                name = self.text.get(f"{i}.0", f"{i}.end").strip().upper()
                if name:
                    self.character_counts[name] = self.character_counts.get(name, 0) + 1
                    self.character_names.add(name)
        # 刷新Tree
        for i in self.char_tree.get_children():
            self.char_tree.delete(i)
        for name in sorted(self.character_names):
            cnt = self.character_counts.get(name, 0)
            self.char_tree.insert("", tk.END, values=(cnt,), text=name)

    # ---------- 事件 ----------
    def on_text_modified(self, event=None):
        self.text.edit_modified(False)
        self._refresh_scene_list()
        self._refresh_cards()
        self._rebuild_character_stats()
        self._update_status()

    def on_key_release(self, event=None):
        self._update_status()

    # ---------- 统计/页数 ----------
    def _estimate_pages(self):
        # 近似算法：按标准剧本Courier 12pt约每页 ~ 54 行
        # 我们根据类型给与不同“行权重”，对白更紧凑
        num = int(self.text.index("end-1c").split(".")[0])
        lines_equiv = 0.0
        for i in range(1, num + 1):
            tag = self._get_line_tag(i)
            if tag == "scene":
                lines_equiv += 1.2
            elif tag == "action":
                lines_equiv += 1.0
            elif tag == "character":
                lines_equiv += 0.6
            elif tag == "dialogue":
                lines_equiv += 0.9
            elif tag == "parenthetical":
                lines_equiv += 0.6
            elif tag == "transition":
                lines_equiv += 0.8
            else:
                content = self.text.get(f"{i}.0", f"{i}.end").strip()
                lines_equiv += 1.0 if content else 0.2
        pages = max(1, round(lines_equiv / 54.0, 1))
        return pages

    def _update_status(self, prefix=None):
        content = self.text.get("1.0", "end-1c")
        words = len(content.split())
        chars = len(content)
        line_idx = self.text.index("insert").split(".")[0]
        col_idx = self.text.index("insert").split(".")[1]
        pages = self._estimate_pages()
        msg = f"{' | ' + prefix if prefix else ''} 行:{line_idx} 列:{col_idx} | 字数:{chars} 词数:{words} | 预计页数:{pages}"
        self.status.config(text=msg)

    # ---------- 公共 ----------
    def _confirm_discard_changes(self):
        current = self.text.get("1.0", tk.END)
        if self.filepath is None and current.strip() == "":
            return True
        if current != self.last_saved_text:
            return messagebox.askyesno("未保存", "当前更改尚未保存，确定放弃吗？")
        return True

    def exit_app(self):
        if not self._confirm_discard_changes():
            return
        self.root.destroy()

    def _start_autosave(self):
        def autosave():
            try:
                if self.filepath:
                    current = self.text.get("1.0", tk.END)
                    if current != self.last_saved_text:
                        with open(self.filepath, "w", encoding="utf-8") as f:
                            f.write(current)
                        self.last_saved_text = current
                        self._update_status("自动保存")
            finally:
                self.root.after(self.autosave_interval_ms, autosave)
        self.root.after(self.autosave_interval_ms, autosave)


def main():
    root = tk.Tk()
    app = ScriptWriterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
