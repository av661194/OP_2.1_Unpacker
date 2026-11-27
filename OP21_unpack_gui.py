#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import fnmatch
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from OP21_unpacker_core import NativeVFSUnpacker, get_app_dir


class UnpackWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Распаковщик архивов ОП-2.1 (.dbz / .db)")
        self.geometry("860x560")

        self.vfs = None
        self.all_entries = []
        self.msg_q = queue.Queue()
        self.out_dir = os.path.join(get_app_dir(), "gamedata_unpacked")

        self._init_widgets()
        self.after(100, self._check_queue)
        self.after(150, self._load_vfs)

    def _init_widgets(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="Папка распаковки:").grid(row=0, column=0, sticky="w")
        self.out_var = tk.StringVar(value=self.out_dir)
        ttk.Entry(top, textvariable=self.out_var, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=(6, 0)
        )

        flt_bar = ttk.Frame(self, padding=(8, 2))
        flt_bar.pack(fill="x")
        ttk.Label(flt_bar, text="Фильтр по маске:").pack(side="left")
        self.flt_var = tk.StringVar()
        self.flt_var.trace_add("write", lambda *_: self._reload_tree())
        ttk.Entry(flt_bar, textvariable=self.flt_var).pack(
            side="left", fill="x", expand=True, padx=6
        )
        ttk.Label(flt_bar, text="пример: config\\weapons\\*.ltx").pack(side="left")

        mid = ttk.Frame(self, padding=8)
        mid.pack(fill="both", expand=True)
        self.table = ttk.Treeview(mid, columns=("real", "path"), show="headings")
        self.table.heading("real", text="Размер (байт)")
        self.table.heading("path", text="Путь внутри архива")
        self.table.column("real", width=130, anchor="e")
        self.table.column("path", width=670, anchor="w")

        sb = ttk.Scrollbar(mid, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=sb.set)
        self.table.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        self.btn_sel = ttk.Button(
            bar, text="Извлечь выделенное", command=self._run_selected, state="disabled"
        )
        self.btn_sel.pack(side="left")
        self.btn_all = ttk.Button(
            bar, text="Извлечь всё", command=self._run_all, state="disabled"
        )
        self.btn_all.pack(side="left", padx=6)

        self.pbar = ttk.Progressbar(self, mode="determinate")
        self.pbar.pack(fill="x", padx=8)

        self.info_var = tk.StringVar(value="Чтение архивов из папки программы...")
        ttk.Label(self, textvariable=self.info_var, padding=(8, 4)).pack(fill="x")

    def _load_vfs(self):
        try:
            self.vfs = NativeVFSUnpacker()
            self.all_entries = self.vfs.list_all_files()
        except Exception as exc:
            self.info_var.set("Ошибка инициализации xrCore.dll")
            messagebox.showerror("Ошибка", str(exc))
            return

        self._reload_tree()
        if self.all_entries:
            self.btn_sel.configure(state="normal")
            self.btn_all.configure(state="normal")
        self.info_var.set(f"Найдено файлов в архивах: {len(self.all_entries)}")

    def _filtered(self):
        mask = self.flt_var.get().strip().replace("/", "\\").lower()
        if not mask:
            return self.all_entries
        return [e for e in self.all_entries if fnmatch.fnmatch(e["name"].lower(), mask)]

    def _reload_tree(self):
        self.table.delete(*self.table.get_children())
        for e in self._filtered():
            self.table.insert("", "end", values=(e["real"], e["name"]))

    def _run_selected(self):
        sel = self.table.selection()
        if not sel:
            return
        cur_list = self._filtered()
        chosen = [cur_list[self.table.index(item)] for item in sel]
        self._start_job(chosen)

    def _run_all(self):
        self._start_job(self._filtered())

    def _start_job(self, items):
        if not items:
            return
        self.btn_sel.configure(state="disabled")
        self.btn_all.configure(state="disabled")
        self.pbar.configure(maximum=len(items), value=0)
        threading.Thread(
            target=self._worker, args=(items, self.out_dir), daemon=True
        ).start()

    def _worker(self, items, target_dir):
        self.vfs.init_worker_thread()

        ok = 0
        last_err = ""
        for idx, e in enumerate(items, 1):
            try:
                rel = e["name"].replace("\\", os.sep).lstrip(os.sep)
                full_out = os.path.join(target_dir, rel)
                self.vfs.extract_to_disk(e, full_out)
                ok += 1
                if ok % 500 == 0:
                    self.vfs.compact_memory()
            except Exception as exc:
                last_err = f"{e['name']}: {exc}"

            if idx % 25 == 0 or idx == len(items):
                self.msg_q.put(("step", idx))

        self.msg_q.put(("finish", (ok, len(items), target_dir, last_err)))


    def _check_queue(self):
        try:
            while True:
                tag, val = self.msg_q.get_nowait()
                if tag == "step":
                    self.pbar.configure(value=val)
                elif tag == "finish":
                    ok, total, folder, err = val
                    msg = f"Извлечено: {ok} из {total} -> {folder}"
                    if err:
                        msg += f" | Ошибка: {err}"
                    self.info_var.set(msg)
                    self.btn_sel.configure(state="normal")
                    self.btn_all.configure(state="normal")
        except queue.Empty:
            pass
        self.after(100, self._check_queue)


if __name__ == "__main__":
    UnpackWindow().mainloop()
