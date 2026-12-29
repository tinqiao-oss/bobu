"""Creation times identify processes across PID reuse, and parents tell who started what."""

import os
import sys
from pathlib import Path

from .store import is_file


def process_started_at(pid):
    if not isinstance(pid, int) or not 0 < pid < 2**32:
        return None
    try:
        if sys.platform == "win32":
            import ctypes as c
            from ctypes import wintypes as w

            api = c.WinDLL("kernel32", use_last_error=True)
            api.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
            api.OpenProcess.restype = w.HANDLE
            api.CloseHandle.argtypes = (w.HANDLE,)
            api.GetExitCodeProcess.argtypes = (w.HANDLE, c.POINTER(w.DWORD))
            api.GetProcessTimes.argtypes = (w.HANDLE,) + (c.POINTER(w.FILETIME),) * 4
            handle = api.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                code = w.DWORD()
                if not api.GetExitCodeProcess(handle, c.byref(code)) or code.value != 259:
                    return None
                created, exited, kernel, user = (w.FILETIME() for _ in range(4))
                if api.GetProcessTimes(handle, created, exited, kernel, user):
                    ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
                    return (ticks - 116444736000000000) / 10_000_000
                return None
            finally:
                api.CloseHandle(handle)
        if sys.platform.startswith("linux"):
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
            if fields[0] in (b"Z", b"X"):
                return None
            boot = Path("/proc/stat").read_bytes().split(b"btime ")[1].split()[0]
            return int(boot) + int(fields[19]) / os.sysconf("SC_CLK_TCK")
        import subprocess
        import time

        try:
            output = subprocess.run(
                ["ps", "-p", str(pid), "-o", "stat=", "-o", "lstart="],
                capture_output=True, timeout=1, env={"LC_ALL": "C"},
            ).stdout.decode().split(None, 1)
        except subprocess.TimeoutExpired:
            return None
        if output and not output[0].startswith("Z"):
            return time.mktime(time.strptime(output[1].strip(), "%a %b %d %H:%M:%S %Y"))
    except (OSError, ValueError, IndexError, OverflowError, TimeoutError):
        pass
    return None


def _table():
    """Parent and program name of every process."""
    if sys.platform != "win32":
        import subprocess

        output = subprocess.run(["ps", "-eo", "pid=,ppid=,comm="], capture_output=True, timeout=2).stdout
        rows = (line.split(None, 2) for line in output.decode(errors="replace").splitlines())
        return {int(r[0]): (int(r[1]), os.path.basename(r[2])) for r in rows if len(r) == 3}
    import ctypes as c
    from ctypes import wintypes as w

    class Entry(c.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", c.c_size_t), ("module", w.DWORD),
                    ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                    ("name", w.WCHAR * 260)]

    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateToolhelp32Snapshot.argtypes, api.CreateToolhelp32Snapshot.restype = (w.DWORD, w.DWORD), w.HANDLE
    api.Process32FirstW.argtypes = api.Process32NextW.argtypes = (w.HANDLE, c.POINTER(Entry))
    api.CloseHandle.argtypes = (w.HANDLE,)
    handle = api.CreateToolhelp32Snapshot(2, 0)
    if handle == w.HANDLE(-1).value:
        return {}
    try:
        found, entry = {}, Entry(size=c.sizeof(Entry))
        more = api.Process32FirstW(handle, c.byref(entry))
        while more:
            found[entry.pid] = entry.parent, entry.name
            more = api.Process32NextW(handle, c.byref(entry))
        return found
    finally:
        api.CloseHandle(handle)


def any_named(starts):
    """Whether a program whose name starts like this is running. True if that cannot be told."""
    import subprocess

    try:
        return any(name.lower().startswith(starts) for _, name in _table().values())
    except (OSError, ValueError, subprocess.SubprocessError):
        return True


def oldest(starts):
    """When the programs whose names start like this began, the one that runs longest. None if none runs."""
    import subprocess

    try:
        pids = [pid for pid, (_, name) in _table().items() if name.lower().startswith(starts)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return min(filter(None, map(process_started_at, pids)), default=None)


def started_before(name, when):
    """The process of this program that began last before that time, but not long before."""
    import subprocess

    try:
        pids = [pid for pid, (_, program) in _table().items() if program.lower().partition(".")[0] == name]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    born = {pid: process_started_at(pid) for pid in pids}
    # Some systems only tell full seconds.
    return max((pid for pid in pids if born[pid] and when - 60 < born[pid] < when + 1), key=born.get, default=None)


def _shell_parents(pid):
    """Git Bash replaces a process when it starts a script, so on Windows the parent of the new one looks
    gone. The ps of Git Bash, next to that program and to the library they share, knows the real ones: {pid: parent}."""
    import subprocess

    if sys.platform != "win32" or not (path := _program(pid)):
        return {}
    ps = Path(path).with_name("ps.exe")
    if not is_file(ps) or not is_file(ps.with_name("msys-2.0.dll")):
        return {}
    try:
        # It looks at its input when it starts, and would hang on ours while the feed waits for a line there.
        output = subprocess.run([ps, "-e", "-l"], stdin=subprocess.DEVNULL, capture_output=True, timeout=2,
                                creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    # A letter in front tells that a process is stopped or waits for input.
    rows = [line.lstrip(b"SIO \t").split(None, 4) for line in output.splitlines()]
    rows = [[int(value) for value in row[:4]] for row in rows if len(row) == 5 and all(value.isdigit() for value in row[:4])]
    real = {own: windows for own, _, _, windows in rows}
    return {windows: real[parent] for _, parent, _, windows in rows if parent in real}


def _program(pid):
    """The path of a running program on Windows."""
    import ctypes as c
    from ctypes import wintypes as w

    api = c.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.argtypes, api.OpenProcess.restype = (w.DWORD, w.BOOL, w.DWORD), w.HANDLE
    api.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
    api.CloseHandle.argtypes = (w.HANDLE,)
    handle = api.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        path, size = c.create_unicode_buffer(32768), w.DWORD(32768)
        return path.value if api.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)) else None
    finally:
        api.CloseHandle(handle)


def ancestors(pid):
    """(pid, program name) of the processes that led to this one, nearest first."""
    import subprocess

    try:
        table = _table()
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    chain, found, born, shell = [pid], [], process_started_at(pid), None
    while pid in table and born is not None and len(found) < 50:
        parent = table[pid][0]
        started = process_started_at(parent)
        # A parent that is younger than its child only got the number of the real one.
        if parent not in table or started is None or started > born + 1:
            if shell is not None:
                break
            shell = _shell_parents(pid)
            parent = next((shell[known] for known in reversed(chain) if known in shell), None)
            started = process_started_at(parent)
            if parent not in table or parent in chain or started is None:
                break
        pid, born = parent, started
        chain.append(pid)
        found.append((pid, table[pid][1].lower()))
    return found
