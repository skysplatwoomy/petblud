#!/usr/bin/env python3
"""Self-contained Seedy desktop pet for Linux Mint XFCE (GTK 3)."""

import math
import os
import random
import signal
import socket
import sys
import tempfile
import json
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk


WIDTH, HEIGHT = 116, 126
# Native cell size inside seedy-spritesheet.webp (8 cols × 11 rows).
SHEET_FW, SHEET_FH = 192, 208
SHEET_COLS = 8

# name -> (row, frame_count, fps)
ANIM_DEFS = {
    "idle":       (0, 7, 6.0),
    "walk_right": (1, 8, 10.0),
    "walk_left":  (2, 8, 10.0),
    "wave":       (3, 4, 8.0),
    "jump":       (4, 5, 12.0),
    "dizzy":      (5, 8, 10.0),
    "eat":        (6, 6, 7.0),
    "code":       (7, 6, 6.0),
    "cheer":      (8, 6, 10.0),
    "fall":       (9, 8, 12.0),
    "spin":       (10, 8, 14.0),
}

# One-shot emotes that should finish before locomotion resumes.
ONE_SHOTS = frozenset({"wave", "cheer", "dizzy", "eat", "code", "spin"})
IDLE_SPECIALS = ("wave", "eat", "code", "cheer")
WALK_SPEED = 40.0
HARD_LAND_SPEED = 420.0
FALL_SPEED = 280.0
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "seedy"
CONFIG_FILE = CONFIG_DIR / "settings.json"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", tempfile.gettempdir()))
SOCKET_PATH = RUNTIME_DIR / f"seedy-{os.getuid()}.sock"
DEFAULT_SETTINGS = {
    "gravity": True,
    "physics_multiplier": 1.0,
    "size_percent": 100.0,
    "collision": False,
}
MIN_SIZE_PERCENT = 10.0
MAX_SIZE_PERCENT = 500.0


def _load_settings():
    try:
        settings = json.loads(CONFIG_FILE.read_text())
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return DEFAULT_SETTINGS.copy()
    try:
        physics_multiplier = float(settings.get("physics_multiplier", 1.0))
    except (TypeError, ValueError):
        physics_multiplier = DEFAULT_SETTINGS["physics_multiplier"]
    try:
        size_percent = float(settings.get("size_percent", 100.0))
    except (TypeError, ValueError):
        size_percent = DEFAULT_SETTINGS["size_percent"]
    return {
        "gravity": bool(settings.get("gravity", DEFAULT_SETTINGS["gravity"])),
        "physics_multiplier": max(0.1, min(5.0, physics_multiplier)),
        "size_percent": max(MIN_SIZE_PERCENT, min(MAX_SIZE_PERCENT, size_percent)),
        "collision": bool(settings.get("collision", DEFAULT_SETTINGS["collision"])),
    }


def _save_settings(settings):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2) + "\n")
    temporary.replace(CONFIG_FILE)


def _send_manager_command(command):
    """Forward a launch command to the current user's Seedy manager."""
    payload = (json.dumps(command, separators=(",", ":")) + "\n").encode()
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(0.4)
    try:
        client.connect(str(SOCKET_PATH))
        client.sendall(payload)
        return True
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        return False
    finally:
        client.close()


class SeedyManager:
    """Own all pets in one GTK process and coordinate shared work."""

    def __init__(self):
        self.pets = []
        self.settings = _load_settings()
        self.settings_mtime = None
        self.server = None
        self.socket_channel = None
        self.socket_source = None
        self.update_source = None
        self.shutting_down = False
        self.last = GLib.get_monotonic_time() / 1_000_000
        self.sprite_cache = {}

    def start(self):
        if not self._start_socket():
            # A live manager owns the socket; forward this launch to it.
            if _send_manager_command({"action": "spawn", "count": 1}):
                return False
            # Otherwise the socket is stale from a crashed manager.
            try:
                SOCKET_PATH.unlink()
            except (FileNotFoundError, OSError):
                pass
            if not self._start_socket():
                return None
        signal.signal(signal.SIGTERM, self._on_sigterm)
        self.update_source = GLib.timeout_add(16, self.tick)
        self.spawn()
        return True

    def _start_socket(self):
        SOCKET_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server.bind(str(SOCKET_PATH))
            self.server.listen(16)
            self.server.setblocking(False)
        except OSError:
            if self.server is not None:
                self.server.close()
            self.server = None
            return False
        try:
            SOCKET_PATH.chmod(0o600)
        except OSError:
            pass
        self.socket_channel = GLib.IOChannel.unix_new(self.server.fileno())
        self.socket_channel.set_close_on_unref(False)
        self.socket_source = GLib.io_add_watch(
            self.socket_channel,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
            self._on_socket_ready,
        )
        return True

    def get_frames(self, width, height):
        key = (width, height)
        if key not in self.sprite_cache:
            self.sprite_cache[key] = Seedy._load_frames(width, height)
        return self.sprite_cache[key]

    def _on_socket_ready(self, _source, condition):
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            return True
        data = b""
        try:
            client, _address = self.server.accept()
            client.settimeout(0.2)
            data = client.recv(4096)
        except (BlockingIOError, OSError):
            return True
        finally:
            try:
                client.close()
            except (UnboundLocalError, AttributeError):
                pass
        for line in data.decode(errors="ignore").splitlines():
            try:
                command = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(command, dict):
                continue
            if command.get("action") == "spawn":
                try:
                    count = max(1, min(100, int(command.get("count", 1))))
                except (TypeError, ValueError):
                    count = 1
                self.spawn(count)
        return True

    def spawn(self, count=1):
        for _ in range(max(0, int(count))):
            self.pets.append(Seedy(self, self.settings))

    def remove(self, pet):
        if pet in self.pets:
            self.pets.remove(pet)
        if not self.pets and not self.shutting_down:
            self.shutdown()

    def apply_settings(self, settings):
        if settings["size_percent"] != self.settings["size_percent"]:
            self.sprite_cache.clear()
        self.settings = settings
        for pet in tuple(self.pets):
            pet._apply_settings(settings)

    def refresh_settings(self):
        try:
            mtime = CONFIG_FILE.stat().st_mtime_ns
        except FileNotFoundError:
            return
        if mtime != self.settings_mtime:
            self.settings_mtime = mtime
            self.apply_settings(_load_settings())

    def broadcast_explosion(self, x, y):
        for pet in tuple(self.pets):
            pet.apply_explosion(x, y)

    def detonate_all(self):
        for pet in tuple(self.pets):
            pet.apply_random_explosion()

    def kill_all(self):
        self.shutting_down = True
        for pet in tuple(self.pets):
            pet.destroy()
        self.pets.clear()
        self.shutdown()

    def kill_all_except(self, survivor):
        for pet in tuple(self.pets):
            if pet is not survivor:
                pet.destroy()

    def tick(self):
        if self.shutting_down:
            return GLib.SOURCE_REMOVE
        self.refresh_settings()
        now = GLib.get_monotonic_time() / 1_000_000
        dt = min(0.033, max(0.0, now - self.last))
        self.last = now
        for pet in tuple(self.pets):
            pet.tick(dt)
        if self.settings["collision"]:
            self._apply_collisions()
        for pet in tuple(self.pets):
            pet.move(round(pet.x), round(pet.y))
        return GLib.SOURCE_CONTINUE

    def _apply_collisions(self):
        # Pairwise checks are cheapest for small groups. At larger counts use
        # a uniform grid to avoid comparing pets that are far apart.
        if len(self.pets) <= 24:
            for index, own in enumerate(self.pets):
                for other in self.pets[index + 1:]:
                    self._resolve_collision(own, other)
            return

        cell_size = max(max(p.width, p.height) for p in self.pets)
        grid = {}
        for pet in self.pets:
            cell_x = math.floor((pet.x + pet.width / 2) / cell_size)
            cell_y = math.floor((pet.y + pet.height / 2) / cell_size)
            grid.setdefault((cell_x, cell_y), []).append(pet)

        checked = set()
        for (cell_x, cell_y), own_group in grid.items():
            for offset_x in (-1, 0, 1):
                for offset_y in (-1, 0, 1):
                    for own in own_group:
                        for other in grid.get((cell_x + offset_x, cell_y + offset_y), ()):
                            if own is other:
                                continue
                            pair = tuple(sorted((id(own), id(other))))
                            if pair in checked:
                                continue
                            checked.add(pair)
                            self._resolve_collision(own, other)

    @staticmethod
    def _resolve_collision(own, other):
        own_width = own.width * 0.62
        own_height = own.height * 0.62
        other_width = other.width * 0.62
        other_height = other.height * 0.62
        dx = own.x + own.width / 2 - (other.x + other.width / 2)
        dy = own.y + own.height / 2 - (other.y + other.height / 2)
        overlap_x = (own_width + other_width) / 2 - abs(dx)
        overlap_y = (own_height + other_height) / 2 - abs(dy)
        if overlap_x <= 0 or overlap_y <= 0:
            return
        if overlap_x < overlap_y:
            direction = 1 if dx >= 0 else -1
            own.x += direction * overlap_x * 0.5
            other.x -= direction * overlap_x * 0.5
            own.vx += direction * 120
            other.vx -= direction * 120
        else:
            direction = 1 if dy >= 0 else -1
            own.y += direction * overlap_y * 0.5
            other.y -= direction * overlap_y * 0.5
            own.vy += direction * 120
            other.vy -= direction * 120

    def _on_sigterm(self, _signum, _frame):
        GLib.idle_add(self._shutdown_from_signal)

    def _shutdown_from_signal(self):
        self.shutdown()
        return GLib.SOURCE_REMOVE

    def shutdown(self):
        if self.shutting_down and self.server is None:
            return
        self.shutting_down = True
        if self.update_source is not None:
            GLib.source_remove(self.update_source)
            self.update_source = None
        if self.socket_source is not None:
            GLib.source_remove(self.socket_source)
            self.socket_source = None
        self.socket_channel = None
        if self.server is not None:
            self.server.close()
            self.server = None
        try:
            SOCKET_PATH.unlink()
        except (FileNotFoundError, OSError):
            pass
        Gtk.main_quit()


class Seedy(Gtk.Window):
    def __init__(self, manager, settings):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.manager = manager
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_app_paintable(True)
        self.connect("draw", self.clear_background)
        self.connect("destroy", self._on_destroy)

        screen = self.get_screen()
        rgba = screen.get_rgba_visual()
        if rgba is not None:
            self.set_visual(rgba)

        self.size_percent = settings["size_percent"]
        self.width = max(1, round(WIDTH * self.size_percent / 100.0))
        self.height = max(1, round(HEIGHT * self.size_percent / 100.0))
        self.frames = self.manager.get_frames(self.width, self.height)
        first = self.frames["idle"][0]
        self.image = Gtk.Image.new_from_pixbuf(first)
        event_box = Gtk.EventBox()
        event_box.set_visible_window(False)
        event_box.add(self.image)
        event_box.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        event_box.connect("button-press-event", self.on_press)
        event_box.connect("button-release-event", self.on_release)
        event_box.connect("motion-notify-event", self.on_motion)
        self.add(event_box)

        self.screen_w = screen.get_width()
        self.screen_h = screen.get_height()
        self.x = random.uniform(0, max(0, self.screen_w - self.width))
        self.y = random.uniform(0, max(0, self.screen_h - self.height))
        self.vx, self.vy = 260.0, 0.0
        self.gravity_enabled = settings["gravity"]
        self.physics_modifier = settings["physics_multiplier"]
        self.collision_enabled = settings["collision"]
        self.dragging = False
        self.did_drag = False
        self.drag_dx = self.drag_dy = 0.0
        self.press_root_x = self.press_root_y = 0.0
        # Recent pointer samples (t, x, y) used to estimate throw velocity on release.
        self.drag_samples = []

        self.anim = "idle"
        self.frame_i = 0
        self.frame_t = 0.0
        self.anim_loop = True
        self.facing = 1  # 1 = right, -1 = left
        self.cheer_on_land = False
        self.pending_one_shot = None  # set on hard land / hop, applied when grounded
        self.special_timer = random.uniform(4.5, 5.5)
        self.code_time_remaining = 0.0

        self.show_all()
        self.move(round(self.x), round(self.y))
        self._destroyed = False

    def _on_destroy(self, _widget):
        if not self._destroyed:
            self._destroyed = True
            self.manager.remove(self)

    def _show_context_menu(self, event):
        menu = Gtk.Menu()

        gravity_item = Gtk.CheckMenuItem.new_with_label("Gravity")
        gravity_item.set_active(self.gravity_enabled)
        gravity_item.connect("toggled", self._on_gravity_toggled)
        menu.append(gravity_item)

        physics_item = Gtk.MenuItem.new_with_label("Set physics multiplier...")
        physics_item.connect("activate", self._on_physics_settings)
        menu.append(physics_item)

        global_settings_item = Gtk.MenuItem.new_with_label("Global settings...")
        global_settings_item.connect("activate", self._on_global_settings)
        menu.append(global_settings_item)

        menu.append(Gtk.SeparatorMenuItem())
        spawn_item = Gtk.MenuItem.new_with_label("Spawn Seedys...")
        spawn_item.connect("activate", self._on_spawn_seedys)
        menu.append(spawn_item)

        explode_item = Gtk.MenuItem.new_with_label("Explode")
        explode_item.connect("activate", self._on_explode)
        menu.append(explode_item)

        menu.append(Gtk.SeparatorMenuItem())
        kill_item = Gtk.MenuItem.new_with_label("Kill this Seedy")
        kill_item.connect("activate", self._on_kill_this)
        menu.append(kill_item)
        kill_all_item = Gtk.MenuItem.new_with_label("Kill all Seedys")
        kill_all_item.connect("activate", self._on_kill_all)
        menu.append(kill_all_item)
        kill_others_item = Gtk.MenuItem.new_with_label("Kill all Seedys but this one")
        kill_others_item.connect("activate", self._on_kill_all_except)
        menu.append(kill_others_item)
        detonate_all_item = Gtk.MenuItem.new_with_label("Detonate all Seedys")
        detonate_all_item.connect("activate", self._on_detonate_all)
        menu.append(detonate_all_item)

        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_gravity_toggled(self, item):
        self.gravity_enabled = item.get_active()

    def _on_global_settings(self, _item):
        settings = _load_settings()
        dialog = Gtk.Dialog(
            title="Seedy global settings",
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Apply", Gtk.ResponseType.OK)

        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)

        gravity = Gtk.CheckButton(label="Gravity")
        gravity.set_active(settings["gravity"])
        content.pack_start(gravity, False, False, 0)

        collision = Gtk.CheckButton(label="Collision between Seedys")
        collision.set_active(settings["collision"])
        content.pack_start(collision, False, False, 0)

        label = Gtk.Label(label="Physics multiplier (speed and acceleration)")
        label.set_xalign(0)
        content.pack_start(label, False, False, 0)
        adjustment = Gtk.Adjustment(
            value=settings["physics_multiplier"],
            lower=0.1,
            upper=5.0,
            step_increment=0.1,
            page_increment=0.5,
            page_size=0,
        )
        multiplier = Gtk.SpinButton(adjustment=adjustment, climb_rate=0.1, digits=1)
        multiplier.set_numeric(True)
        content.pack_start(multiplier, False, False, 0)

        size_label = Gtk.Label(label="Size (%)")
        size_label.set_xalign(0)
        content.pack_start(size_label, False, False, 0)
        size_adjustment = Gtk.Adjustment(
            value=settings["size_percent"],
            lower=MIN_SIZE_PERCENT,
            upper=MAX_SIZE_PERCENT,
            step_increment=1.0,
            page_increment=10.0,
            page_size=0,
        )
        size = Gtk.SpinButton(adjustment=size_adjustment, climb_rate=1.0, digits=1)
        size.set_numeric(True)
        content.pack_start(size, False, False, 0)

        dialog.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            settings = {
                "gravity": gravity.get_active(),
                "physics_multiplier": multiplier.get_value(),
                "size_percent": size.get_value(),
                "collision": collision.get_active(),
            }
            _save_settings(settings)
            self.manager.apply_settings(settings)
        dialog.destroy()

    def _on_spawn_seedys(self, _item):
        dialog = Gtk.Dialog(
            title="Spawn Seedys",
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Spawn", Gtk.ResponseType.OK)

        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)
        label = Gtk.Label(label="How many Seedys should be spawned?")
        label.set_xalign(0)
        content.pack_start(label, False, False, 0)
        adjustment = Gtk.Adjustment(value=1, lower=1, upper=100, step_increment=1, page_increment=5, page_size=0)
        count = Gtk.SpinButton(adjustment=adjustment, climb_rate=1, digits=0)
        count.set_numeric(True)
        content.pack_start(count, False, False, 0)

        dialog.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            self.manager.spawn(count.get_value_as_int())
        dialog.destroy()

    def _apply_settings(self, settings):
        self.gravity_enabled = settings["gravity"]
        self.physics_modifier = settings["physics_multiplier"]
        self.collision_enabled = settings["collision"]
        self._set_size(settings["size_percent"])

    def _set_size(self, size_percent):
        size_percent = max(MIN_SIZE_PERCENT, min(MAX_SIZE_PERCENT, float(size_percent)))
        if size_percent == self.size_percent:
            return
        # XFCE can keep a compositor shadow from the old mapped surface when a
        # transparent undecorated window is resized in place.  Unmap it before
        # changing the allocation so the new surface is classified with the
        # existing DOCK/decorations hints when it is shown again.
        was_visible = self.get_visible()
        if was_visible:
            self.hide()
        self.size_percent = size_percent
        self.width = max(1, round(WIDTH * size_percent / 100.0))
        self.height = max(1, round(HEIGHT * size_percent / 100.0))
        self.frames = self.manager.get_frames(self.width, self.height)
        self._apply_frame()
        self.x = min(max(0, self.x), max(0, self.screen_w - self.width))
        self.y = min(max(0, self.y), max(0, self.screen_h - self.height))
        self.resize(self.width, self.height)
        self.move(round(self.x), round(self.y))
        if was_visible:
            self.show_all()

    def _on_explode(self, _item):
        display = Gdk.Display.get_default()
        pointer = display.get_default_seat().get_pointer()
        _screen, x, y = pointer.get_position()
        self.manager.broadcast_explosion(x, y)

    def apply_explosion(self, origin_x, origin_y):
        center_x = self.x + self.width / 2
        center_y = self.y + self.height / 2
        dx = center_x - origin_x
        dy = center_y - origin_y
        distance = math.hypot(dx, dy)
        if distance < 1:
            angle = (id(self) % 16) * math.tau / 16
            dx, dy, distance = math.cos(angle), math.sin(angle), 1

        strength = 1050 / max(1.0, distance / 180.0)
        self.vx += dx / distance * strength
        self.vy += dy / distance * strength
        self.facing = 1 if self.vx >= 0 else -1
        self.pending_one_shot = "dizzy"
        self._set_anim("jump", loop=True, restart=True)

    def _on_kill_this(self, _item):
        self.destroy()

    def _on_kill_all(self, _item):
        self.manager.kill_all()

    def _on_kill_all_except(self, _item):
        self.manager.kill_all_except(self)

    def _on_detonate_all(self, _item):
        self.manager.detonate_all()

    def apply_random_explosion(self):
        angle = random.uniform(0.0, math.tau)
        strength = random.uniform(750.0, 1150.0)
        self.vx += math.cos(angle) * strength
        self.vy += math.sin(angle) * strength
        self.facing = 1 if self.vx >= 0 else -1
        self.pending_one_shot = "dizzy"
        self._set_anim("jump", loop=True, restart=True)

    def _on_physics_settings(self, _item):
        dialog = Gtk.Dialog(
            title="Seedy physics",
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Apply", Gtk.ResponseType.OK)

        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(8)

        label = Gtk.Label(label="Physics multiplier (speed and acceleration)")
        label.set_xalign(0)
        content.pack_start(label, False, False, 0)

        adjustment = Gtk.Adjustment(
            value=self.physics_modifier,
            lower=0.1,
            upper=5.0,
            step_increment=0.1,
            page_increment=0.5,
            page_size=0,
        )
        spin = Gtk.SpinButton(adjustment=adjustment, climb_rate=0.1, digits=1)
        spin.set_numeric(True)
        spin.set_value(self.physics_modifier)
        content.pack_start(spin, False, False, 0)

        dialog.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            self.physics_modifier = spin.get_value()
        dialog.destroy()

    @staticmethod
    def _load_frames(width, height):
        """Slice spritesheet into scaled animation frame lists; fall back to idle PNG."""
        base = Path(__file__).resolve().parent
        sheet_path = base / "seedy-spritesheet.webp"
        idle_path = base / "seedy-idle.png"
        frames = {}

        sheet = None
        try:
            sheet = GdkPixbuf.Pixbuf.new_from_file(str(sheet_path))
        except GLib.Error as exc:
            print(f"Seedy: could not load spritesheet ({exc}); using static idle.", file=sys.stderr)

        if sheet is not None and sheet.get_width() >= SHEET_FW and sheet.get_height() >= SHEET_FH:
            for name, (row, count, _fps) in ANIM_DEFS.items():
                seq = []
                for col in range(count):
                    cell = GdkPixbuf.Pixbuf.new(
                        sheet.get_colorspace(),
                        sheet.get_has_alpha(),
                        sheet.get_bits_per_sample(),
                        SHEET_FW,
                        SHEET_FH,
                    )
                    sheet.copy_area(col * SHEET_FW, row * SHEET_FH, SHEET_FW, SHEET_FH, cell, 0, 0)
                    seq.append(cell.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR))
                frames[name] = seq
            return frames

        # Static fallback: every anim is a single idle frame.
        source = GdkPixbuf.Pixbuf.new_from_file(str(idle_path))
        sprite = source.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
        return {name: [sprite] for name in ANIM_DEFS}

    def clear_background(self, _widget, context):
        context.set_operator(1)  # CAIRO_OPERATOR_SOURCE
        context.set_source_rgba(0, 0, 0, 0)
        context.paint()
        context.set_operator(2)  # CAIRO_OPERATOR_OVER
        return False

    def _clamp_velocity(self, vx, vy):
        return (
            max(-1800, min(1800, vx)),
            max(-1800, min(1800, vy)),
        )

    def _record_drag_sample(self, x_root, y_root, now=None):
        """Keep a short trail of pointer positions for throw velocity."""
        if now is None:
            now = GLib.get_monotonic_time() / 1_000_000
        self.drag_samples.append((now, x_root, y_root))
        # Keep ~120ms of history so a brief pause before release doesn't erase the throw.
        cutoff = now - 0.12
        self.drag_samples = [s for s in self.drag_samples if s[0] >= cutoff]

    def _velocity_from_samples(self):
        """Estimate throw velocity from recent drag samples (not just last frame)."""
        samples = list(self.drag_samples)
        # Ignore a brief hold-still at the end of a drag so release doesn't zero momentum.
        while len(samples) >= 2:
            _t0, x0, y0 = samples[-2]
            _t1, x1, y1 = samples[-1]
            if math.hypot(x1 - x0, y1 - y0) < 1.5:
                samples.pop()
            else:
                break
        if len(samples) < 2:
            return 0.0, 0.0
        t0, x0, y0 = samples[0]
        t1, x1, y1 = samples[-1]
        dt = t1 - t0
        if dt < 0.01:
            return 0.0, 0.0
        return self._clamp_velocity((x1 - x0) / dt, (y1 - y0) / dt)

    def _set_anim(self, name, *, loop=True, restart=False):
        if name not in self.frames:
            name = "idle"
        if name == self.anim and not restart:
            self.anim_loop = loop
            return
        self.anim = name
        self.anim_loop = loop
        if name != "code":
            self.code_time_remaining = 0.0
        self.frame_i = 0
        self.frame_t = 0.0
        self._apply_frame()

    def _apply_frame(self):
        seq = self.frames.get(self.anim) or self.frames["idle"]
        if not seq:
            return
        i = min(self.frame_i, len(seq) - 1)
        self.image.set_from_pixbuf(seq[i])

    def _advance_anim(self, dt):
        seq = self.frames.get(self.anim) or self.frames["idle"]
        if len(seq) <= 1:
            return
        if self.anim == "code":
            self.code_time_remaining = max(0.0, self.code_time_remaining - dt)
        fps = ANIM_DEFS.get(self.anim, (0, 1, 8.0))[2]
        self.frame_t += dt
        step = 1.0 / max(1.0, fps)
        while self.frame_t >= step:
            self.frame_t -= step
            self.frame_i += 1
            if self.frame_i >= len(seq):
                if self.anim == "code" and self.code_time_remaining > 0:
                    self.frame_i = 0
                    self._apply_frame()
                    continue
                if self.anim_loop:
                    self.frame_i = 0
                else:
                    self.frame_i = len(seq) - 1
                    self.frame_t = 0.0
                    # One-shot finished → clear back to locomotion next pick.
                    if self.anim in ONE_SHOTS:
                        self.anim = None  # force re-pick
                    break
            self._apply_frame()

    def _one_shot_playing(self):
        return self.anim in ONE_SHOTS and not self.anim_loop

    def _start_one_shot(self, name):
        if name not in self.frames:
            return
        self.pending_one_shot = None
        self.code_time_remaining = 10.0 if name == "code" else 0.0
        self._set_anim(name, loop=False, restart=True)

    def _pick_anim(self, on_floor, impact_speed):
        # Dragging: freeze on a mid-air grab pose.
        if self.dragging and self.did_drag:
            self._set_anim("jump", loop=True)
            # Hold the peak jump frame while carried.
            seq = self.frames["jump"]
            self.frame_i = min(2, len(seq) - 1)
            self._apply_frame()
            return

        # Let one-shots finish (anim becomes None when they end).
        if self.anim is not None and self._one_shot_playing():
            return

        if on_floor:
            if self.pending_one_shot:
                shot = self.pending_one_shot
                self.pending_one_shot = None
                self.cheer_on_land = False
                self._start_one_shot(shot)
                return
            if self.cheer_on_land and abs(self.vx) < WALK_SPEED and impact_speed < HARD_LAND_SPEED:
                self.cheer_on_land = False
                self._start_one_shot("cheer")
                return
            if abs(self.vx) >= WALK_SPEED:
                self.facing = 1 if self.vx > 0 else -1
                self._set_anim("walk_right" if self.vx > 0 else "walk_left", loop=True)
            else:
                self._set_anim("idle", loop=True)
            return

        # Airborne
        if not self.gravity_enabled:
            self._set_anim("idle", loop=True)
            return
        if self.vy < -40:
            self._set_anim("jump", loop=True)
        elif self.vy > FALL_SPEED:
            self._set_anim("fall", loop=True)
        else:
            # Apex / soft float: last jump frame or gentle fall start.
            self._set_anim("jump", loop=True)
            seq = self.frames["jump"]
            self.frame_i = len(seq) - 1
            self._apply_frame()

    def _maybe_idle_special(self, dt, on_floor):
        if not on_floor or self.did_drag:
            return
        if self._one_shot_playing() or abs(self.vx) >= WALK_SPEED:
            return
        self.special_timer -= dt
        if self.special_timer > 0:
            return
        self.special_timer = random.uniform(4.5, 5.5)
        # The laptop is an uncommon idle event: about 10% of idle checks.
        name = random.choices(
            IDLE_SPECIALS,
            weights=(30, 30, 10, 30),
            k=1,
        )[0]
        self._start_one_shot(name)

    def _hop(self, local_x):
        """Give Seedy a bounce; bias sideways based on which side was clicked."""
        self.vy = -720
        self.vx += 150 if local_x < self.width / 2 else -150
        self.facing = 1 if self.vx >= 0 else -1
        self.cheer_on_land = True
        self.pending_one_shot = None
        self._set_anim("jump", loop=True, restart=True)

    def on_press(self, _widget, event):
        if event.button == 3:
            self._show_context_menu(event)
            return True
        if event.button == 1:
            # Left press may become a drag, or a hop if released without moving.
            self.dragging = True
            self.did_drag = False
            self.drag_dx, self.drag_dy = event.x, event.y
            self.press_root_x, self.press_root_y = event.x_root, event.y_root
            now = GLib.get_monotonic_time() / 1_000_000
            self.drag_samples = [(now, event.x_root, event.y_root)]
        return True

    def on_motion(self, _widget, event):
        if self.dragging:
            moved = math.hypot(
                event.x_root - self.press_root_x,
                event.y_root - self.press_root_y,
            )
            # Small movement counts as a click-hold, not a drag.
            # Higher threshold so slight pointer jitter still registers as a hop.
            if not self.did_drag:
                if moved < 18:
                    return True
                self.did_drag = True
                self.vx = self.vy = 0
                self.cheer_on_land = False
                self.pending_one_shot = None
                now = GLib.get_monotonic_time() / 1_000_000
                self.drag_samples = [(now, event.x_root, event.y_root)]
                self._set_anim("jump", loop=True, restart=True)
            now = GLib.get_monotonic_time() / 1_000_000
            self._record_drag_sample(event.x_root, event.y_root, now)
            self.vx, self.vy = self._velocity_from_samples()
            if abs(self.vx) > 1:
                self.facing = 1 if self.vx > 0 else -1
            self.x = min(max(0, event.x_root - self.drag_dx), self.screen_w - self.width)
            self.y = min(max(0, event.y_root - self.drag_dy), self.screen_h - self.height)
            self.move(round(self.x), round(self.y))
        return True

    def on_release(self, _widget, event):
        if event.button == 1 and self.dragging:
            if not self.did_drag:
                # Single left click → hop.
                self._hop(event.x)
            else:
                now = GLib.get_monotonic_time() / 1_000_000
                self._record_drag_sample(event.x_root, event.y_root, now)
                # Keep the throw velocity from the drag trail; do not recompute from a
                # zero-length release delta (which used to kill all momentum).
                self.vx, self.vy = self._velocity_from_samples()
                speed = math.hypot(self.vx, self.vy)
                if speed > 900:
                    self.pending_one_shot = "dizzy"
                elif speed > 500:
                    self.pending_one_shot = "spin"
            self.drag_samples = []
            self.dragging = False
            self.did_drag = False
        return True

    def tick(self, dt):
        floor = self.screen_h - self.height
        impact_speed = 0.0

        # Only freeze physics once the pointer has actually started dragging.
        if not (self.dragging and self.did_drag):
            modifier = self.physics_modifier
            if self.gravity_enabled:
                self.vy += 1350 * modifier * dt
            self.x += self.vx * modifier * dt
            self.y += self.vy * modifier * dt
            if self.x < 0:
                self.x, self.vx = 0, abs(self.vx) * 0.8
                self.facing = 1
            elif self.x > self.screen_w - self.width:
                self.x, self.vx = self.screen_w - self.width, -abs(self.vx) * 0.8
                self.facing = -1
            if self.y < 0:
                self.y, self.vy = 0, abs(self.vy) * 0.7
            elif self.y > floor:
                impact_speed = abs(self.vy)
                self.y = floor
                self.vy = -abs(self.vy) * 0.58
                self.vx *= 0.9
                if abs(self.vy) < 55:
                    self.vy = 0
                if (
                    impact_speed >= HARD_LAND_SPEED
                    and not self.cheer_on_land
                    and self.pending_one_shot is None
                    and not self._one_shot_playing()
                ):
                    self.pending_one_shot = "dizzy"
                elif (
                    impact_speed >= HARD_LAND_SPEED * 0.7
                    and self.pending_one_shot is None
                    and not self._one_shot_playing()
                    and self.anim == "fall"
                ):
                    self.pending_one_shot = "spin"
            if abs(self.vx) < 2:
                self.vx = 0

        on_floor = self.y >= floor - 1.0 and self.vy >= -1.0
        dragging = self.dragging and self.did_drag
        self._maybe_idle_special(dt, on_floor and not dragging)
        self._pick_anim(on_floor, impact_speed)
        if self.anim is None:
            # One-shot ended; pick locomotion immediately.
            self._pick_anim(on_floor, 0.0)
        # Hold grab pose while dragged; don't advance mid-air frames under the cursor.
        if self.anim is not None and not dragging:
            self._advance_anim(dt)
        return True


def main():
    if "--spawn" in sys.argv[1:] and _send_manager_command({"action": "spawn", "count": 1}):
        return 0
    initialized, _argv = Gtk.init_check()
    if not initialized:
        display = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        target = display or "the current display"
        print(
            f"Seedy: could not connect to {target}. Run it from the logged-in desktop session.",
            file=sys.stderr,
        )
        return 1
    manager = SeedyManager()
    started = manager.start()
    if started is False:
        return 0
    if started is None:
        print(f"Seedy: could not start manager socket at {SOCKET_PATH}", file=sys.stderr)
        return 1
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
