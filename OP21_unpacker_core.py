#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import ctypes, os, struct, sys


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


class NativeVFSUnpacker:
    def __init__(self):
        if struct.calcsize("P") * 8 != 32:
            raise RuntimeError("Требуется 32-битный Python (py -3-32).")

        app_dir = get_app_dir()
        dll_path = os.path.join(app_dir, "xrCore.dll")
        if not os.path.isfile(dll_path):
            raise FileNotFoundError(f"Не найден {dll_path}")

        os.add_dll_directory(app_dir)
        os.environ["PATH"] = app_dir + os.pathsep + os.environ.get("PATH", "")
        self.dll = ctypes.WinDLL(dll_path)

        va = ctypes.windll.kernel32.VirtualAlloc
        va.restype = ctypes.c_void_p

        self._thunk_cache = {}
        def thunk(addr, args, res=None):
            key = (addr, tuple(args), res)
            if key not in self._thunk_cache:
                stub = b"\x58\x59\x50\xB8" + addr.to_bytes(4, "little") + b"\xFF\xE0"
                mem = va(0, len(stub), 0x3000, 0x40)
                ctypes.memmove(mem, stub, len(stub))
                self._thunk_cache[key] = ctypes.WINFUNCTYPE(res, ctypes.c_void_p, *args)(mem)
            return self._thunk_cache[key]

        self._thunk = thunk

        fs_path = os.path.join(app_dir, "fsgame.ltx")
        if not os.path.isfile(fs_path):
            with open(fs_path, "w", encoding="cp1251") as f:
                f.write(
                    "$app_data_root$ = true| false| $fs_root$| userdata\\\n"
                    "$game_data$ = false| true| $fs_root$| gamedata\\\n"
                    "$logs$ = true| false| $app_data_root$| logs\\\n"
                )

        prev_cwd = os.getcwd()
        try:
            os.chdir(app_dir)
            core_obj = getattr(self.dll, "?Core@@3VxrCore@@A")
            core_init_p = ctypes.cast(
                getattr(self.dll, "?_initialize@xrCore@@QAEXPBDP6AX0@ZH0@Z"),
                ctypes.c_void_p,
            ).value
            thunk(
                core_init_p,
                [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p],
            )(core_obj, b"op21_unpack", None, 1, b"fsgame.ltx")
        finally:
            os.chdir(prev_cwd)

        fs_ptr_addr = ctypes.cast(
            getattr(self.dll, "?xr_FS@@3PAVCLocatorAPI@@A"), ctypes.c_void_p
        ).value
        self.xr_fs = ctypes.c_void_p.from_address(fs_ptr_addr).value

        flist_open_p = ctypes.cast(
            getattr(
                self.dll,
                "?file_list_open@CLocatorAPI@@QAEPAV?$xr_vector@PADV?$xalloc@PAD@@@@PBD0I@Z",
            ),
            ctypes.c_void_p,
        ).value
        flist_close_p = ctypes.cast(
            getattr(
                self.dll,
                "?file_list_close@CLocatorAPI@@QAEXAAPAV?$xr_vector@PADV?$xalloc@PAD@@@@@Z",
            ),
            ctypes.c_void_p,
        ).value
        exist_p = ctypes.cast(
            getattr(self.dll, "?exist@CLocatorAPI@@QAEPBUfile@1@PBD0@Z"),
            ctypes.c_void_p,
        ).value
        ropen_p = ctypes.cast(
            getattr(self.dll, "?r_open@CLocatorAPI@@QAEPAVIReader@@PBD0@Z"),
            ctypes.c_void_p,
        ).value
        rclose_p = ctypes.cast(
            getattr(self.dll, "?r_close@CLocatorAPI@@QAEXAAPAVIReader@@@Z"),
            ctypes.c_void_p,
        ).value

        self._file_list_open = thunk(
            flist_open_p,
            [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32],
            ctypes.c_void_p,
        )
        self._file_list_close = thunk(flist_close_p, [ctypes.c_void_p])
        self._exist = thunk(
            exist_p, [ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p
        )
        self._r_open = thunk(
            ropen_p, [ctypes.c_char_p, ctypes.c_char_p], ctypes.c_void_p
        )
        self._r_close = thunk(rclose_p, [ctypes.c_void_p])

    def _reader_read_all(self, reader_ptr: int, size: int) -> bytes:
        if size <= 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        vtable = ctypes.c_uint32.from_address(reader_ptr).value
        r_method_addr = ctypes.c_uint32.from_address(vtable + 4).value
        self._thunk(r_method_addr, [ctypes.c_void_p, ctypes.c_int32])(
            reader_ptr, buf, size
        )
        return buf.raw

    def list_all_files(self):
        entries = []
        seen = set()
        for root_tag in (b"$game_data$", b"$fs_root$"):
            vec_ptr = self._file_list_open(self.xr_fs, root_tag, b"", 1)
            if not vec_ptr:
                continue
            begin_p = ctypes.c_uint32.from_address(vec_ptr).value
            end_p = ctypes.c_uint32.from_address(vec_ptr + 4).value
            count = (end_p - begin_p) // 4 if end_p > begin_p else 0

            for i in range(count):
                str_addr = ctypes.c_uint32.from_address(begin_p + i * 4).value
                if not str_addr:
                    continue
                raw_s = ctypes.c_char_p(str_addr).value
                full_rel = raw_s.decode("cp1251", errors="replace")

                low = full_rel.lower()
                if root_tag == b"$fs_root$":
                    idx_gd = low.find("gamedata\\")
                    if idx_gd == -1:
                        continue
                    clean_name = full_rel[idx_gd + len("gamedata\\") :]
                else:
                    clean_name = full_rel

                if not clean_name or clean_name in seen:
                    continue
                seen.add(clean_name)

                # Читаем точный size_real из CLocatorAPI::file (+0x10 / +16)
                sz = 0
                frec = self._exist(self.xr_fs, root_tag, raw_s)
                if frec:
                    sz = max(0, ctypes.c_uint32.from_address(frec + 16).value)

                entries.append({
                    "name": clean_name,
                    "real": sz,
                    "vfs_path": full_rel,
                    "tag": root_tag,
                })

            vec_holder = ctypes.c_void_p(vec_ptr)
            self._file_list_close(self.xr_fs, ctypes.byref(vec_holder))

        entries.sort(key=lambda item: item["name"].lower())
        return entries

    def read_file(self, entry: dict) -> bytes:
        rel_b = entry["vfs_path"].encode("cp1251")
        tag = entry["tag"]
        r_ptr = self._r_open(self.xr_fs, tag, rel_b)
        if not r_ptr:
            raise IOError(f"Не удалось открыть файл в VFS: {entry['name']}")
        try:
            # Точный размер в открытом IReader/CStreamReader находится по смещению +48 (0x30)
            sz = entry.get("real", 0)
            if sz <= 0:
                sz = max(0, ctypes.c_uint32.from_address(r_ptr + 48).value)
            return self._reader_read_all(r_ptr, sz)
        finally:
            r_h = ctypes.c_void_p(r_ptr)
            self._r_close(self.xr_fs, ctypes.byref(r_h))

    def extract_to_disk(self, entry: dict, dst_path: str) -> None:
        rel_b = entry["vfs_path"].encode("cp1251")
        r_ptr = self._r_open(self.xr_fs, entry["tag"], rel_b)
        if not r_ptr:
            raise IOError(f"Ошибка открытия в VFS: {entry['name']}")
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        try:
            sz = entry.get("real", 0) or max(0, ctypes.c_uint32.from_address(r_ptr + 48).value)
            vtable = ctypes.c_uint32.from_address(r_ptr).value
            read_fn = self._thunk(ctypes.c_uint32.from_address(vtable + 4).value, [ctypes.c_void_p, ctypes.c_int32])
            buf = ctypes.create_string_buffer(min(max(sz, 1), 1048576))
            with open(dst_path, "wb") as wf:
                left = sz
                while left > 0:
                    step = min(left, 1048576)
                    read_fn(r_ptr, buf, step)
                    wf.write(memoryview(buf)[:step])
                    left -= step
        finally:
            r_h = ctypes.c_void_p(r_ptr)
            self._r_close(self.xr_fs, ctypes.byref(r_h))

    def init_worker_thread(self) -> None:
        """Регистрирует текущий фоновый поток в подсистеме памяти xrCore.dll."""
        if hasattr(self.dll, "?_initialize_cpu_thread@@YAXXZ"):
            fn = ctypes.CFUNCTYPE(None)(
                ctypes.cast(
                    getattr(self.dll, "?_initialize_cpu_thread@@YAXXZ"),
                    ctypes.c_void_p,
                ).value
            )
            fn()

    def compact_memory(self) -> None:
        """Вызывает xrMemory::mem_compact() для предотвращения фрагментации кучи."""
        if hasattr(self.dll, "?Memory@@3VxrMemory@@A") and hasattr(
            self.dll, "?mem_compact@xrMemory@@QAEXXZ"
        ):
            mem_obj = ctypes.cast(
                getattr(self.dll, "?Memory@@3VxrMemory@@A"), ctypes.c_void_p
            ).value
            compact_fn = self._thunk(
                ctypes.cast(
                    getattr(self.dll, "?mem_compact@xrMemory@@QAEXXZ"),
                    ctypes.c_void_p,
                ).value,
                [],
            )
            compact_fn(mem_obj)

