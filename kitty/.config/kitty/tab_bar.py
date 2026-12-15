"""Shared tab labels and local macOS/Linux network history in Kitty.

The native timer reads kernel byte counters without spawning programs.
Physical interfaces are counted once, excluding tunnels and bridges.
Linux network namespaces without hardware use their default interface.
"""

from collections import deque
import ctypes as c
import json
from math import ceil, log10
import os
from pathlib import Path
import re
import shlex
import sys
from time import monotonic
from urllib.parse import unquote, urlsplit


class InterfaceData64(c.Structure):
    # Public Darwin ABI: net/if_var.h, struct if_data64, packed to 4 bytes.
    _layout_ = "ms"  # Preserve the layout selected by _pack_ on Python < 3.14.
    _pack_ = 4
    _fields_ = [("metadata", c.c_ubyte * 8), ("mtu", c.c_uint32), ("metric", c.c_uint32),
                ("baudrate", c.c_uint64), ("packets", c.c_uint64 * 5),
                ("ibytes", c.c_uint64), ("obytes", c.c_uint64),
                ("multicast_drops", c.c_uint64 * 4), ("timing", c.c_uint32 * 2),
                ("lastchange", c.c_uint32 * 2)]


class InterfaceMibData(c.Structure):
    # Public Darwin ABI: net/if_mib.h, struct ifmibdata.
    _fields_ = [("name", c.c_char * 16), ("flags_queue", c.c_uint32 * 9),
                ("data", InterfaceData64)]


def parse_counters(output):
    counters = {}
    size = c.sizeof(InterfaceMibData)
    if len(output) % size:
        raise ValueError("incomplete interface snapshot")
    for pos in range(0, len(output), size):
        interface = InterfaceMibData.from_buffer_copy(output, pos)
        name = interface.name.decode("ascii", "replace")
        if re.fullmatch(r"en\d+", name):
            counters[name] = (interface.data.ibytes, interface.data.obytes)
    return counters


_sysctl = None


def read_mac_counters():
    global _sysctl
    if _sysctl is None:
        if c.sizeof(InterfaceMibData) != 180 or InterfaceMibData.data.offset != 52:
            raise ValueError("unsupported Darwin interface ABI")
        _sysctl = c.CDLL(None, use_errno=True).sysctl
        _sysctl.argtypes = [c.POINTER(c.c_int), c.c_uint, c.c_void_p, c.POINTER(c.c_size_t), c.c_void_p, c.c_size_t]
        _sysctl.restype = c.c_int
    # CTL_NET / PF_LINK / NETLINK_GENERIC / IFMIB_IFALLDATA / IFDATA_GENERAL.
    # The routing API's if_msghdr2 can contain truncated byte counters on macOS.
    mib = (c.c_int * 6)(4, 18, 0, 3, 0, 1)
    for _ in range(3):
        size = c.c_size_t()
        if _sysctl(mib, 6, None, c.byref(size), None, 0):
            raise OSError(c.get_errno(), "network counters unavailable")
        if size.value > 8 * 1024 * 1024:
            raise ValueError("interface snapshot too large")
        buffer = c.create_string_buffer(size.value)
        if not _sysctl(mib, 6, buffer, c.byref(size), None, 0):
            return parse_counters(buffer.raw[:size.value])
        if c.get_errno() != 12:  # ENOMEM: an interface changed between the two reads.
            raise OSError(c.get_errno(), "network counters unavailable")
    raise OSError("interfaces kept changing")


def linux_default_interface(proc_net, interfaces):
    routes = []
    try:
        for line in (proc_net / "route").read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 11 and fields[0] in interfaces:
                try:
                    if fields[1] == fields[7] == "00000000" and int(fields[3], 16) & 1:
                        routes.append((int(fields[6]), fields[0]))
                except ValueError:
                    continue
    except OSError:
        pass
    if not routes:
        try:
            for line in (proc_net / "ipv6_route").read_text().splitlines():
                fields = line.split()
                if len(fields) == 10 and fields[-1] in interfaces:
                    try:
                        if fields[0] == "0" * 32 and fields[1] == "00" and int(fields[8], 16) & 1:
                            routes.append((int(fields[5], 16), fields[-1]))
                    except ValueError:
                        continue
        except OSError:
            pass
    return min(routes)[1] if routes else None


def read_linux_counters(proc_net=Path("/proc/net"), sys_net=Path("/sys/class/net")):
    counters = {}
    for line in (proc_net / "dev").read_text().splitlines():
        if ":" not in line:
            continue
        name, values = line.rsplit(":", 1)
        name, fields = name.strip(), values.split()
        if name == "lo" or len(fields) != 16:
            continue
        try:
            rx, tx = int(fields[0]), int(fields[8])
        except ValueError:
            continue
        if rx >= 0 and tx >= 0:
            counters[name] = (rx, tx)
    physical = {name: value for name, value in counters.items() if (sys_net / name / "device").exists()}
    if physical:
        return physical
    # Containers expose veth devices without a hardware parent. Choose one
    # default interface rather than summing bridge and tunnel traffic twice.
    interface = linux_default_interface(proc_net, counters)
    return {interface: counters[interface]} if interface else {}


def read_counters():
    if sys.platform == "darwin":
        return read_mac_counters()
    if sys.platform.startswith("linux"):
        return read_linux_counters()
    return {}


class NetworkHistory:
    def __init__(self):
        self.samples = deque(maxlen=90)
        self.previous = None
        self.previous_time = None
        self.rx = self.tx = 0.0
        self.status = "starting"

    def update(self, counters, now):
        if not counters:
            self.previous = self.previous_time = None
            self.samples.append((now, None, None))
            self.status = "unavailable"
            return
        elapsed = now - self.previous_time if self.previous_time is not None else 0
        common = counters.keys() & self.previous.keys() if self.previous else set()
        # Resume, reconnect, new interfaces and resets must not create spikes.
        reset = any(counters[n][i] < self.previous[n][i] for n in common for i in (0, 1))
        if common and 0 < elapsed <= 5 and not reset:
            self.rx, self.tx = [
                sum(counters[n][i] - self.previous[n][i] for n in common) * 8 / elapsed
                for i in (0, 1)
            ]
            self.samples.append((now, self.rx, self.tx))
            self.status = "ready"
        else:
            self.samples.append((now, None, None))
            if elapsed > 5:
                self.samples.clear()
            self.status = "starting"
        self.previous, self.previous_time = counters, now


def chart_data(samples, now, count):
    bins = [[None, None] for _ in range(count)]
    for stamp, rx, tx in samples:
        if not now - 60 < stamp <= now or rx is None:
            continue
        pos = min(count - 1, int((stamp - (now - 60)) * count / 60))
        for channel, value in enumerate((rx, tx)):
            bins[pos][channel] = max(bins[pos][channel] or 0, value)
    peak = max((v or 0 for pair in bins for v in pair), default=0)
    # A shared 1/2/5 scale keeps RX and TX comparable, with a quiet 100 kb/s floor.
    peak = max(peak, 100_000)
    decade = 10 ** int(log10(peak))
    scale = next(m * decade for m in (1, 2, 5, 10) if m * decade >= peak)
    glyphs = "▁▂▃▄▅▆▇█"
    graphs = tuple(
        "".join("·" if pair[c] is None else glyphs[min(7, ceil(pair[c] / scale * 7))] for pair in bins)
        for c in (0, 1)
    )
    return graphs, scale


def compact_rate(value):
    for multiplier, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if value >= multiplier:
            number = value / multiplier
            return (f"{number:.1f}" if number < 99.95 else f"{number:.0f}") + suffix
    return f"{value:.0f}"


class NetworkMonitor:
    def __init__(self):
        from kitty.fast_data_types import add_timer
        self.history = NetworkHistory()
        self.closed = False
        self.sample()
        self.timer = add_timer(self.refresh, 1.0, True)

    def sample(self):
        try:
            counters = read_counters()
        except (OSError, ValueError):
            counters = {}
        self.history.update(counters, monotonic())

    def snapshot(self):
        h = self.history
        return list(h.samples), h.rx, h.tx, h.status

    def refresh(self, timer_id):
        from kitty.fast_data_types import get_boss, get_options
        if get_options().tab_bar_style != "custom":
            self.close()
            return
        boss = get_boss()
        if boss and not self.closed:
            self.sample()
            for manager in boss.all_tab_managers:
                manager.update_tab_bar_data()
                manager.mark_tab_bar_dirty()

    def close(self):
        if self.closed:
            return
        from kitty.fast_data_types import remove_timer
        self.closed = True
        remove_timer(self.timer)


_monitor = None
_remote_locations = {}


def plain_title(title):
    title = re.sub(r"\x1b\[[0-9;:]*m", "", title)
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "", title).strip()


def command_name(command):
    try:
        words = shlex.split(plain_title(command))
    except ValueError:
        words = command.split()
    # Show the executable, never arguments that may contain credentials.
    while words and (re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", words[0]) or words[0] in ("command", "exec")):
        words.pop(0)
    return words[0].rsplit("/", 1)[-1] if words else ""


def compact_title(title):
    # Parse only the shell's host: path convention; keep other labels intact.
    title = plain_title(title)
    host, separator, detail = title.partition(": ")
    if separator and re.fullmatch(r"(?:[^\s@:/]+@)?[^\s@:/]+", host):
        if not host.startswith("root@"):
            host = host.rsplit("@", 1)[-1]
        if detail.startswith(("/", "~", "…/")):
            detail = compact_title(detail)
        else:
            detail = detail.split()[0] if detail.split() else ""
        return f"{host}:{detail}" if detail else host
    if title in ("~", "~/", "/"):
        return title.rstrip("/") or "/"
    if title.startswith(("/", "~/", "…/")):
        return title.rstrip("/").rsplit("/", 1)[-1]
    return title or "shell"


def shell_state(window):
    if window.child_is_remote:
        return None
    value = window.user_vars.get("terminal_dotfiles_state", "")
    if not value:
        return None
    try:
        state = json.loads(value)
        if not isinstance(state, dict) or state.get("v") != 1:
            return None
        owner = state.get("pid")
        if type(owner) is not int or owner < 1 or state.get("phase") not in ("prompt", "running"):
            return None
        if not all(isinstance(state.get(field), str) for field in ("cwd", "context", "command")):
            return None
        # Kubie shells and their supervisor need not share a foreground group.
        # Trust the publishing shell in this PTY session, not another process's
        # environment. getsid also rejects metadata from an exited shell.
        root_pid = window.child.pid
        if os.getsid(owner) != os.getsid(root_pid):
            return None
    except (OSError, ValueError, TypeError, OverflowError):
        return None
    return state


def kubie_label(window):
    state = shell_state(window)
    return plain_title(state["context"]) if state else ""


def process_executable(pid):
    # argv[0] can be an argument to exec -a or a rewritten process title.
    # Ask the kernel for the executable, without reading argv or the environment.
    if not pid:
        return ""
    try:
        if sys.platform == "darwin":
            path = c.create_string_buffer(4096)  # PROC_PIDPATHINFO_MAXSIZE
            if c.CDLL(None).proc_pidpath(pid, path, len(path)) > 0:
                return os.fsdecode(path.value)
        elif sys.platform == "linux":
            return os.readlink(f"/proc/{pid}/exe")
    except (OSError, AttributeError):
        pass  # Process exited, access denied or API unavailable.
    return ""


def local_program(pid):
    executable = os.path.basename(process_executable(pid))
    if not executable.isprintable():
        return ""
    return "" if executable in ("bash", "zsh", "fish", "sh", "dash", "login", "kitten", "kitty", "kubie", "starship") else executable


def remote_title(window, title):
    key = window.id
    host, directory = _remote_locations.get(key, ("", ""))
    prefix, separator, detail = title.partition(": ")
    if separator and re.fullmatch(r"(?:[^\s@:/]+@)?[^\s@:/]+", prefix):
        new_host = prefix if prefix.startswith("root@") else prefix.rsplit("@", 1)[-1]
        if new_host != host:
            directory = ""
        host = new_host
    else:
        detail = title
    location, running, command = detail.partition(" · ")
    if location.startswith(("/", "~", "…/")):
        directory = compact_title(location)
        command = command_name(command) if running else ""
    else:
        command = command_name(detail)
    # OSC 7 is also available when a TUI replaces the shell's window title.
    try:
        reported = urlsplit(window.screen.last_reported_cwd or "")
    except ValueError:
        reported = urlsplit("")
    if not directory and reported.scheme == "file" and reported.hostname and host and reported.hostname.split(".")[0] == host.rsplit("@", 1)[-1].split(".")[0]:
        directory = compact_title(unquote(reported.path))
    if len(_remote_locations) > 256:
        _remote_locations.pop(next(iter(_remote_locations)))
    _remote_locations[key] = host, directory
    identity = f"{host}:{directory}" if host and directory else host or directory
    if not identity:
        return compact_title(title)
    return f"{identity} {command}" if command else identity


def sgr_rgb(text, channel):
    color = None
    for parameters in re.findall(r"\x1b\[([0-9;:]*)m", text):
        values = [int(value) for value in parameters.replace(":", ";").split(";") if value]
        for i in range(len(values) - 4):
            if values[i:i + 2] == [channel, 2] and all(0 <= value <= 255 for value in values[i + 2:i + 5]):
                color = tuple(values[i + 2:i + 5])
    return color


def contrast(first, second):
    def luminance(rgb):
        values = [value / 255 for value in rgb]
        values = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
        return sum(value * weight for value, weight in zip(values, (0.2126, 0.7152, 0.0722)))
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def accent_kubernetes_icon(title, formatter, raw_context):
    # Old shell snapshots and custom kubeconfigs may have no environment label.
    if not formatter or "☸" not in title:
        return title
    try:
        color = sgr_rgb(raw_context.split("☸", 1)[0], 38)
    except ValueError:
        return title
    if color:
        background = sgr_rgb(formatter.bg.tab, 48)
        if background and contrast(color, background) < 3:
            # Retain the hue while making the icon readable on an active tab.
            target = 0 if sum(background) > 384 else 255
            for amount in (0.2, 0.4, 0.6, 0.8, 1.0):
                adjusted = tuple(round(value * (1 - amount) + target * amount) for value in color)
                if contrast(adjusted, background) >= 3:
                    color = adjusted
                    break
        icon = f"\x1b[38;2;{color[0]};{color[1]};{color[2]}m☸{formatter.fg.tab}"
        return title.replace("☸", icon, 1)
    return title


KUBE_BADGE_COLORS = {"DEV": "a3be8c", "TEST": "ebcb8b", "PROD": "ed8796", "?ENV": "c1a7d5"}
KUBE_PROMPT_PREFIXES = {"DEV": "DEV ", "TEST": "TEST ", "?ENV": "? ENV "}
KUBE_CATEGORIES = ("LAB", "LOCAL", "CORP", "PUBLIC", "?CAT")


def kubernetes_title(state, formatter):
    if not state:
        return ""
    title = plain_title(state["context"])
    environment = state.get("kube_env")
    # A broken active kubeconfig can have a warning badge but no context.
    if not title and environment != "?ENV":
        return ""
    color = state.get("kube_color", KUBE_BADGE_COLORS.get(environment) if isinstance(environment, str) else None)
    if not isinstance(environment, str) or not re.fullmatch(r"[A-Z0-9?_-]{1,12}", environment) or not isinstance(color, str) or not re.fullmatch(r"[0-9a-fA-F]{6}", color):
        return accent_kubernetes_icon(title, formatter, state["context"])

    category = state.get("kube_category")
    if category not in KUBE_CATEGORIES and title.startswith("[☸ ") and title.endswith("]"):
        title = title[3:-1].removeprefix(KUBE_PROMPT_PREFIXES.get(environment, ""))
    badge = environment
    if formatter:
        background = getattr(formatter.bg, "_" + color)
        badge = f"{background}{formatter.fg._171b24}\x1b[1m{badge}\x1b[22m{formatter.bg.tab}{formatter.fg.tab}"
    prefix = f"{badge} {category}" if category in KUBE_CATEGORIES else badge
    return f"{prefix} {title}" if title else prefix


def on_set_user_var(boss, window, data):
    # A user variable alone does not redraw fade. PS0 and preexec run before
    # exec, so look up the foreground PID a little later. Coalesce fast commands.
    if data.get("key") != "terminal_dotfiles_state" or window.child_is_remote:
        return
    from kitty.fast_data_types import add_timer, remove_timer

    def refresh(timer_id):
        window._dotfiles_title_timer = None
        manager = boss.os_window_map.get(window.os_window_id)
        if manager is not None:
            manager.update_tab_bar_data()
            manager.mark_tab_bar_dirty()

    if (pending := getattr(window, "_dotfiles_title_timer", None)) is not None:
        remove_timer(pending)
    window._dotfiles_title_timer = add_timer(refresh, 0.12, False)


def draw_title(data):
    from kitty.fast_data_types import get_boss
    tab = get_boss().tab_for_id(data["tab_id"])
    # An explicitly assigned name always wins, including names with ': '.
    if tab and tab.name:
        return plain_title(tab.name)
    window = tab.active_window if tab else None
    if window is None:
        return "shell"
    title = plain_title(data["title"]) if window.child_is_remote else ""
    pid = getattr(window.child, "pid_for_cwd", None)
    key = (window.child_is_remote, title, window.at_prompt, pid,
           window.user_vars.get("terminal_dotfiles_state", ""))
    now = monotonic()
    cached = getattr(window, "_dotfiles_title_cache", None)
    # Kitty calls this for every tab during both layout and painting. Avoid
    # repeating process/cwd lookups within one frame; expire state promptly.
    if cached is None or len(cached) != 4 or cached[0] != key or now - cached[1] >= 0.1:
        state = shell_state(window)
        cached = window._dotfiles_title_cache = key, now, state, window_title(window, title, state, pid)
    _, _, state, detail = cached
    context = kubernetes_title(state, data.get("fmt"))
    title = " ".join(part for part in (context, detail) if part)
    # Built-in tab styles supply a title budget. The custom renderer measures
    # the complete template first and fits it after allocating column widths.
    if ((limit := data.get("max_title_length", 0)) > 0 and context
            and state.get("kube_category") in KUBE_CATEGORIES and isinstance(environment := state.get("kube_env"), str)):
        from kitty.fast_data_types import wcswidth

        decorations = "".join(data.get(key, "") for key in ("bell_symbol", "activity_symbol", "secure_input_symbol"))
        template_width = len(str(data["index"])) + 3 + wcswidth(decorations)
        width = max(len(environment), limit - template_width)
        fitted = fit_kubernetes_title(title, width, state, detail)
        if fitted is not None:
            return fitted
    return title


def window_title(window, title, state, pid):
    if window.child_is_remote:
        return remote_title(window, title)
    _remote_locations.pop(window.id, None)
    cwd = state["cwd"] if state else window.get_cwd_of_child() or ""
    directory = "~" if cwd == str(Path.home()) else compact_title(cwd) if cwd else ""
    # Local titles and legacy snapshots may contain a whole command line.
    # Foreground lookup also works in Bash 3.2, which has no PS0 hook.
    command = local_program(pid)
    if state and (state["context"] or state.get("kube_env") == "?ENV"):
        return command
    return " ".join(part for part in (directory, command) if part) or "shell"


def fit_kubernetes_title(title, width, state, command):
    from kitty.fast_data_types import wcswidth
    from kitty.tab_bar import truncate_line

    if not state or (category := state.get("kube_category")) not in KUBE_CATEGORIES:
        return None
    context = plain_title(state["context"])
    command_suffix = f" {command}" if command else ""
    tail = f" {category}" + (f" {context}" if context else "") + command_suffix
    if not title.endswith(tail):
        return None

    def cells(value):
        return wcswidth(re.sub(r"\x1b\[[0-9;:]*m", "", value))

    if cells(title) <= width:
        return title
    badge = title[:-len(tail)]
    if cells(badge) > width:
        return truncate_line(title, width)
    prefix = f"{badge} {category}"
    if cells(prefix) > width:
        return badge
    if not context:
        return prefix

    namespace = state.get("kube_namespace")
    suffix = f" / {namespace.rstrip()}" if isinstance(namespace, str) and namespace else ""
    if not suffix or not context.endswith(suffix):
        suffix = ""
    cluster = prefix + " " + context.removesuffix(suffix)
    if cells(cluster) > width:
        return truncate_line(cluster, width) if cells(prefix) + 2 <= width else prefix
    if cells(cluster + command_suffix) > width:
        command_suffix = ""
    if cells(cluster + suffix + command_suffix) <= width:
        return cluster + suffix + command_suffix
    if suffix and cells(cluster + " / …" + command_suffix) <= width:
        return truncate_line(cluster + suffix, width - cells(command_suffix)) + command_suffix
    return cluster + command_suffix


def fit_title(title, width, restore_fg=""):
    from kitty.fast_data_types import wcswidth
    from kitty.tab_bar import truncate_line
    text = re.sub(r"\x1b\[[0-9;:]*m", "", title)
    if wcswidth(text) <= width:
        return title
    prefix = re.match(r" *\d+ (\S+) ", text) if "\x1b[48" in title else None
    badge_end = prefix.end() - 1 if prefix and prefix[1] in KUBE_BADGE_COLORS else 0
    # Keep the whole environment label when the next cell would be the ellipsis.
    if badge_end and width == badge_end:
        return truncate_line(title, width + 1).removesuffix("…")
    identity, separator, command = title.rpartition(" ")
    if separator and width >= 12:
        plain_identity, _, plain_command = text.rpartition(" ")
        identity_size = wcswidth(plain_identity)
        command_size = wcswidth(plain_command)
        # Give a long suffix the cells a short identity does not need.
        command_width = min(command_size, max(width // 2, width - identity_size - 1))
        identity_width = width - command_width - 1
        if identity_width > badge_end:
            if command_size > command_width:
                command = truncate_line(command, command_width)
            if identity_size > identity_width:
                identity = truncate_line(identity, identity_width)
            return identity + restore_fg + " " + command
    return truncate_line(title, width)


def get_monitor():
    global _monitor
    if _monitor is None or _monitor.closed:
        from kitty.fast_data_types import get_boss
        boss = get_boss()
        previous = getattr(boss, "_dotfiles_network_monitor", None)
        if previous is not None:
            previous.close()
        _monitor = NetworkMonitor()
        boss._dotfiles_network_monitor = _monitor
    return _monitor


def format_panel(snapshot, available, now, platform):
    samples, rx, tx, status = snapshot
    label = " Mac " if platform == "darwin" else " Linux "
    # Both modes keep rates and units. Tabs own their width budget first.
    full_width = len(label) + 2 * (1 + 8 + 9 + 1)
    rates_width = len(label) + 2 * (1 + 8 + 1)
    if available < rates_width:
        return [], 0
    full = available >= full_width
    count = 8 if full else 0
    graphs = chart_data(samples, now, count)[0] if count else ("", "")
    segments = [(0xa2adbd, label)]
    if status == "unavailable":
        # An unavailable measurement is different from a measured zero.
        segments += [(0xbf616a, "network unavailable ")]
    else:
        for color, arrow, graph, rate in ((0xa3be8c, "↓", graphs[0], rx), (0x88c0d0, "↑", graphs[1], tx)):
            value = f"{' ' if full else ''}{compact_rate(rate) if status == 'ready' else '--':>5}b/s"
            segments.append((color, f"{arrow}{graph}{value} "))
    # Reserve the same width through warming, zero traffic and errors.
    width = full_width if full else rates_width
    length = sum(len(text) for _, text in segments)
    if length < width:
        segments.append((0xa2adbd, " " * (width - length)))
    return segments, width


def panel_segments(available):
    return format_panel(get_monitor().snapshot(), available, monotonic(), sys.platform)


def allocate_widths(desired, available, priorities=()):
    widths = [0] * len(desired)
    # Focus must not change hit targets or move the neighboring tabs.
    available = max(0, available)
    minimum = min(8, available // max(1, len(desired)))
    for i, want in enumerate(desired):
        widths[i] = min(want, minimum)
    remaining = available - sum(widths)
    for i in priorities:
        extra = min(remaining, max(0, desired[i] - widths[i]))
        widths[i] += extra
        remaining -= extra
    while remaining > 0:
        changed = False
        for i, want in enumerate(desired):
            if widths[i] < want and remaining:
                widths[i] += 1
                remaining -= 1
                changed = True
        if not changed:
            break
    return widths


def draw_network_panel(tab_bar, screen, segments, start, background):
    def paint():
        old_fg, old_bg = screen.cursor.fg, screen.cursor.bg
        screen.cursor.x = start
        screen.cursor.bg = background
        for color, text in segments:
            screen.cursor.fg = (color << 8) | 2
            screen.draw(text)
        screen.cursor.fg, screen.cursor.bg = old_fg, old_bg

    if tab_bar is None or tab_bar.tab_bar_align == "start":
        paint()
        return

    # Kitty aligns the whole row after drawing and recording the tab hit areas.
    # For this row, align only the tabs and then paint the reserved network area.
    original_align = tab_bar.align

    def align_tabs_then_paint():
        tab_bar.align = original_align
        shift = start - tab_bar.tab_extents[-1].x.end - 2  # Leave one cell between tabs and panel.
        if tab_bar.tab_bar_align == "center":
            shift //= 2
        if shift > 0:
            screen.cursor.x = 0
            screen.insert_characters(shift)
            tab_bar.tab_extents = tuple(extent.shifted(x=shift) for extent in tab_bar.tab_extents)
        paint()

    tab_bar.align = align_tabs_then_paint


CLOSE_WIDTH = 3
MIN_CLOSE_TAB = 9  # " 1 a…" plus three button cells and the gap.


def close_layout(desired, available, priorities, enabled):
    # A full row of buttons can cost the graphs, but should not hide
    # the rates if the original labels and a compact panel fit.
    spare = available - sum(desired)
    cost = len(desired) * CLOSE_WIDTH if enabled else 0
    segments, panel = panel_segments(max(0, spare - cost))
    if cost and not panel and spare > 0:
        segments, panel = panel_segments(spare)
    show_all = enabled and spare - panel >= cost
    if show_all:
        desired = [w + CLOSE_WIDTH for w in desired]
    elif enabled:
        # Allocate once independently of focus. Even a short title such
        # as "api" should still have a letter to the left of the ellipsis.
        desired = [max(w, MIN_CLOSE_TAB) for w in desired]
        padding = max(0, available - panel - sum(desired)) // len(desired)
        desired = [w + padding for w in desired]
    return allocate_widths(desired, available - panel, priorities), show_all, segments, panel


def close_fits(title, width, index):
    if width < MIN_CLOSE_TAB + len(str(index)) - 1:
        return False
    # Preserve a colored Kubie badge when it would otherwise be clipped.
    if "\x1b[48" in title:
        text = re.sub(r"\x1b\[[0-9;:]*m", "", title)
        badge = re.match(r" *\d+ \S+", text)
        if badge and badge.end() > width - 1 - CLOSE_WIDTH:
            return False
    return True


class CloseButtons:
    """Handle only our painted × buttons, scoped to one Kitty tab manager."""

    def __init__(self, manager, native, fast):
        self.manager = manager
        self.native = native
        self.fast = fast
        self.renderer = manager.tab_bar.draw_func
        self.visible = set()
        self.pressed = None
        self.last_release = None

    def target_at(self, x, y):
        bar = self.manager.tab_bar
        tab_id = bar.tab_id_at(int(x), int(y))
        if tab_id not in self.visible or len(self.manager.tabs) < 2:
            return None
        # Kitty shifts the extents after drawing for center/end alignment.
        # The inclusive end cell is the gap, outside the button.
        col = (int(x) - bar.window_geometry.left) // bar.cell_width
        for extent in bar.tab_extents:
            if extent.tab_id == tab_id and extent.x.end - CLOSE_WIDTH <= col < extent.x.end:
                return tab_id
        return None

    def release(self):
        tab_id = self.pressed[0]
        self.pressed = None
        tracked = self.fast.get_tab_being_dragged()[:2] == (tab_id, False)
        if tracked:
            self.fast.set_tab_being_dragged()
        return tracked

    def __call__(self, x, y, button, modifiers, action):
        fast, manager = self.fast, self.manager
        bar = manager.tab_bar
        left = button == fast.GLFW_MOUSE_BUTTON_LEFT
        current = bar.draw_func is self.renderer and not bar.is_vertical
        now = monotonic()
        if self.pressed is not None:
            tab_id, px, py, at = self.pressed
            # Match Kitty's five-pixel click tolerance. Moving away cancels
            # permanently, even if the pointer returns before release.
            same = (current and not modifiers and (x - px)**2 + (y - py)**2 < 25
                    and self.target_at(x, y) == tab_id)
            if button == -1 and same:
                return
            tracking = self.release()
            manager.mark_tab_bar_dirty()
            if left and action == fast.GLFW_RELEASE:
                self.last_release = (x, now, True)
                if same and tracking and now - at <= fast.get_click_interval():
                    tab = manager.tab_for_id(tab_id)
                    if tab is not None:
                        fast.get_boss().close_tab(tab)
                return
            if button == -1:
                return

        if current and left:
            if action == fast.GLFW_PRESS and not modifiers:
                target = self.target_at(x, y)
                # A second press can land on a different × or + after closing,
                # or on a newly visible × after activating a narrow tab.
                if self.last_release:
                    prev_x, when, was_close = self.last_release
                    if ((target or was_close) and abs(x - prev_x) <= bar.cell_width * CLOSE_WIDTH
                            and now - when <= max(0.4, fast.get_click_interval())):
                        manager.recent_tab_bar_mouse_events.clear()
                        return
                if target and not fast.get_tab_being_dragged()[0]:
                    self.pressed = (target, x, y, now)
                    manager.recent_tab_bar_mouse_events.clear()
                    # Kitty reports motion and outside releases only while
                    # tracking a press. Never start a drag from the button.
                    fast.set_tab_being_dragged(target, False, x, y)
                    manager.mark_tab_bar_dirty()
                    return
            elif action == fast.GLFW_RELEASE:
                self.last_release = (x, now, False)
        return self.native(x, y, button, modifiers, action)


def close_buttons(manager):
    # Kitty has no public API for a clickable region inside a tab. Leave
    # unsupported versions alone and never wrap a previous reload twice.
    native = getattr(manager, "handle_tab_bar_mouse", None)
    if native is None:
        return None
    previous = getattr(manager, "_dotfiles_close_buttons", None)
    if native is previous:
        if isinstance(previous, CloseButtons) and previous.renderer is manager.tab_bar.draw_func:
            return previous
        if previous.pressed is not None:
            previous.release()
        native = previous.native
    from kitty import fast_data_types as fast
    if not (all(hasattr(manager.tab_bar, key) for key in ("draw_func", "is_vertical", "tab_id_at",
                                                          "tab_extents", "window_geometry", "cell_width"))
            and all(hasattr(manager, key) for key in ("recent_tab_bar_mouse_events", "tabs", "tab_for_id"))
            and all(hasattr(fast, key) for key in ("get_click_interval", "set_tab_being_dragged",
                                                  "get_tab_being_dragged", "GLFW_PRESS", "GLFW_RELEASE",
                                                  "GLFW_MOUSE_BUTTON_LEFT"))):
        return None
    buttons = CloseButtons(manager, native, fast)
    manager.handle_tab_bar_mouse = manager._dotfiles_close_buttons = buttons
    return buttons


def draw_tab(draw_data, screen, tab, before, max_tab_length, index, is_last, extra_data):
    from kitty.fast_data_types import get_boss, wcswidth
    from kitty.tab_bar import apply_title_template, draw_attributed_string, draw_tab_with_fade
    from kitty.utils import color_as_int
    if sys.platform not in ("darwin", "linux") or draw_data.tab_bar_edge not in ("top", "bottom"):
        return draw_tab_with_fade(draw_data, screen, tab, before, max_tab_length, index, is_last, extra_data)

    boss = get_boss()
    manager = boss.os_window_map.get(draw_data.os_window_id)
    tab_bar = manager.tab_bar if manager else None
    buttons = close_buttons(manager)
    if buttons and index == 1 and not extra_data.for_layout:
        buttons.visible.clear()
    data = tab_bar.last_laid_out_tabs if tab_bar is not None else (tab,)
    titles = [apply_title_template(draw_data, item, i + 1).split("\n", 1)[0].rstrip() for i, item in enumerate(data)]
    # SGR prefixes and transient attention icons must not shift tab boundaries.
    stable_titles = [apply_title_template(draw_data, item._replace(is_active=False, needs_attention=False,
                     has_activity_since_last_focus=False), i + 1).split("\n", 1)[0].rstrip()
                     for i, item in enumerate(data)]
    desired = [min(draw_data.max_tab_title_length or 28, wcswidth(re.sub(r"\x1b\[[0-9;:]*m", "", title)) + 1)
               for title in stable_titles]
    # Kitty appends a synthetic tab for both the button and drag targets.
    # Reserve its whole hit area, even when the real tabs need truncating.
    button = getattr(data[-1], "tab_id", 0) < 0 and data[-1].title == "+"
    button_width = 0
    if button:
        desired.pop()
        preferred = 5 if sum(desired) + 6 <= screen.columns else 3
        button_width = min(preferred, max(0, screen.columns - len(desired) - 1))
    available = screen.columns - button_width - 1
    can_close = buttons is not None and len(desired) > 1
    priorities = [i for i, item in enumerate(data) if item.title.startswith("root@")]
    widths, show_all, segments, panel_width = close_layout(desired, available, priorities, can_close)
    if button:
        widths.append(button_width)
    width = widths[index - 1]
    if extra_data.for_layout:
        screen.cursor.x = width
        return width

    show_close = (can_close and tab.tab_id > 0
                  and (show_all or (tab.is_active and close_fits(titles[index - 1], width, index))))
    title_width = width - 1 - (CLOSE_WIDTH if show_close else 0)
    start = sum(widths[:index - 1])
    screen.cursor.x = start
    screen.cursor.bg = (color_as_int(draw_data.tab_bg(tab)) << 8) | 2
    screen.draw(" " * (width if button and is_last else max(0, width - 1)))
    screen.cursor.x = start
    if button and is_last and width:
        screen.cursor.fg = (0x88c0d0 << 8) | 2
        screen.cursor.x = start + width // 2
        screen.draw("+")
    elif title_width > 0:
        title = titles[index - 1]
        if wcswidth(re.sub(r"\x1b\[[0-9;:]*m", "", title)) > title_width:
            fg = color_as_int(draw_data.tab_fg(tab))
            restore_fg = f"\x1b[38;2;{fg >> 16};{(fg >> 8) & 255};{fg & 255}m"
            current = boss.tab_for_id(tab.tab_id)
            cache = getattr(current.active_window, "_dotfiles_title_cache", None) if current and not current.name else None
            fitted = fit_kubernetes_title(title, title_width, *cache[2:]) if cache and len(cache) == 4 else None
            title = fitted if fitted is not None else fit_title(title, title_width, restore_fg)
        draw_attributed_string(title, screen)
    if show_close:
        screen.cursor.x = start + title_width
        screen.cursor.bg = (color_as_int(draw_data.tab_bg(tab)) << 8) | 2
        pressed = buttons.pressed and buttons.pressed[0] == tab.tab_id
        fg = 0xbf616a if pressed else color_as_int(draw_data.tab_fg(tab))
        screen.cursor.fg = (fg << 8) | 2
        screen.cursor.bold = screen.cursor.italic = False
        screen.draw(" × ")
        buttons.visible.add(tab.tab_id)
    screen.cursor.x = start + width
    end = max(start, screen.cursor.x - 1)
    screen.cursor.bg = (color_as_int(draw_data.default_bg) << 8) | 2
    screen.cursor.bold = screen.cursor.italic = False
    if width and not (button and is_last):
        screen.cursor.x -= 1
        screen.draw(" ")
    if is_last and panel_width:
        draw_network_panel(tab_bar, screen, segments, screen.columns - panel_width, screen.cursor.bg)
    return end


# Kitty runs geninclude scripts as __main__, separately from loading the tab renderer.
if __name__ == "__main__" and sys.platform == "darwin":
    # The same =/+ key in U.S. and Russian PC layouts, with or without Shift.
    print("map ctrl+cmd+equal load_config_file")
    print("map ctrl+cmd+shift+equal load_config_file")
    # Keep the original comma shortcut working on the Russian Б key too.
    print("map --allow-fallback=shifted,ascii ctrl+cmd+, load_config_file")
elif __name__ == "__main__" and sys.platform == "linux":
    from platform import freedesktop_os_release

    try:
        release = freedesktop_os_release()
    except OSError:
        release = {}
    if release.get("ID") == "ubuntu":
        if release.get("VERSION_ID") == "24.04":
            print("tab_bar_style custom\ntab_bar_min_tabs 1")
        # Match Ctrl+Shift+Left/Right and override Kitty's pane shortcuts.
        for number in range(1, 10):
            print(f"map --allow-fallback=shifted,ascii ctrl+shift+{number} goto_tab {number}")
