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
from gi.repository import Gdk, GdkPixbuf, GLib, Gio, Gtk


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

# Head-turn poses borrowed from the fall/spin rows, used when Seedy is standing
# still and the mouse pointer is nearby.
# name -> (row, col, mirror, centre angle in degrees; 0 = right, 90 = down)
LOOK_DEFS = {
    "look_right":      (9, 4, False, 0),
    "look_down_right": (9, 6, False, 45),
    "look_down":       (10, 1, False, 90),
    "look_down_left":  (10, 6, False, 135),
    "look_left":       (10, 4, False, 180),
    "look_up_left":    (9, 1, True, -135),
    "look_up":         (9, 0, False, -90),
    "look_up_right":   (9, 1, False, -45),
}
LOOK_RADIUS_MIN = 260.0
LOOK_RADIUS_SCALE = 2.2  # × sprite width
LOOK_EXIT_SCALE = 1.15  # hysteresis so Seedy doesn't flicker at the edge
LOOK_SECTOR_HYSTERESIS = 8.0  # degrees past a sector edge before switching

# One-shot emotes that should finish before locomotion resumes.
ONE_SHOTS = frozenset({"wave", "cheer", "dizzy", "eat", "code", "spin"})
IDLE_SPECIALS = ("wave", "eat", "code", "cheer")
WALK_SPEED = 40.0
HARD_LAND_SPEED = 420.0
FALL_SPEED = 280.0
# Keep the old force cap for autonomous physics, but make throws ease past it
# with diminishing returns instead of stopping abruptly at the threshold.
VELOCITY_LIMIT = 1800.0
THROW_SOFT_RANGE = VELOCITY_LIMIT
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "seedy"
CONFIG_FILE = CONFIG_DIR / "settings.json"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", tempfile.gettempdir()))
SOCKET_PATH = RUNTIME_DIR / f"seedy-{os.getuid()}.sock"
DEFAULT_SETTINGS = {
    "gravity": True,
    "physics_multiplier": 1.0,
    "size_percent": 150.0,
    "collision": True,
    "experiments": {
        "zoomies": True,
        "mouse_force": "off",
        "party_mode": False,
        "afterimages": False,
        "social_mode": "off",
        "dance_breaks": False,
        "screen_wrap": False,
        "moon_jumps": False,
        "bouncy_walls": False,
        "mitosis": False,
        "mitosis_cap": 20,
        "quantum_shuffle": False,
        "wind_tunnel": False,
        "reverse_gravity": False,
        "ice_rink": False,
        "sticky_floor": False,
        "bumblebee": False,
        "hyperdrive": False,
        "bullet_time": False,
        "conga_line": False,
        "tag_game": False,
        "shy_seedys": False,
        "sumo_mode": False,
        "wobble": False,
        "ghost_mode": False,
        "tremor": False,
        "meteor_shower": False,
        "portal_hop": False,
        "ufo_beam": False,
        "freeze_frame": False,
        "improv_night": False,
        "vortex": False,
    },
}
MIN_SIZE_PERCENT = 10.0
MAX_SIZE_PERCENT = 500.0
MOUSE_FORCE_RADIUS = 460.0
MOUSE_FORCE_STRENGTH = 2200.0
MAX_AFTERIMAGES_PER_PET = 4
SETTINGS_REFRESH_INTERVAL = 0.5
MIN_MITOSIS_CAP = 1
MAX_MITOSIS_CAP = 100
SOCIAL_RADIUS = 280.0


def _default_settings():
    """Return an independent copy so fallback callers never share nested state."""
    return {
        **DEFAULT_SETTINGS,
        "experiments": DEFAULT_SETTINGS["experiments"].copy(),
    }


def _load_experiments(value):
    """Return safe, backwards-compatible experiment settings."""
    if not isinstance(value, dict):
        value = {}
    mouse_force = value.get("mouse_force", "off")
    if mouse_force not in {"off", "attract", "repel"}:
        mouse_force = "off"
    social_mode = value.get("social_mode", "off")
    if social_mode not in {"off", "flock", "follow_leader"}:
        social_mode = "off"
    try:
        mitosis_cap = int(value.get("mitosis_cap", 20))
    except (TypeError, ValueError):
        mitosis_cap = 20
    return {
        "zoomies": bool(value.get("zoomies", DEFAULT_SETTINGS["experiments"]["zoomies"])),
        "mouse_force": mouse_force,
        "party_mode": bool(value.get("party_mode", False)),
        "afterimages": bool(value.get("afterimages", False)),
        "social_mode": social_mode,
        "dance_breaks": bool(value.get("dance_breaks", False)),
        "screen_wrap": bool(value.get("screen_wrap", False)),
        "moon_jumps": bool(value.get("moon_jumps", False)),
        "bouncy_walls": bool(value.get("bouncy_walls", False)),
        "mitosis": bool(value.get("mitosis", False)),
        "mitosis_cap": max(MIN_MITOSIS_CAP, min(MAX_MITOSIS_CAP, mitosis_cap)),
        "quantum_shuffle": bool(value.get("quantum_shuffle", False)),
        "wind_tunnel": bool(value.get("wind_tunnel", False)),
        "reverse_gravity": bool(value.get("reverse_gravity", False)),
        "ice_rink": bool(value.get("ice_rink", False)),
        "sticky_floor": bool(value.get("sticky_floor", False)),
        "bumblebee": bool(value.get("bumblebee", False)),
        "hyperdrive": bool(value.get("hyperdrive", False)),
        "bullet_time": bool(value.get("bullet_time", False)),
        "conga_line": bool(value.get("conga_line", False)),
        "tag_game": bool(value.get("tag_game", False)),
        "shy_seedys": bool(value.get("shy_seedys", False)),
        "sumo_mode": bool(value.get("sumo_mode", False)),
        "wobble": bool(value.get("wobble", False)),
        "ghost_mode": bool(value.get("ghost_mode", False)),
        "tremor": bool(value.get("tremor", False)),
        "meteor_shower": bool(value.get("meteor_shower", False)),
        "portal_hop": bool(value.get("portal_hop", False)),
        "ufo_beam": bool(value.get("ufo_beam", False)),
        "freeze_frame": bool(value.get("freeze_frame", False)),
        "improv_night": bool(value.get("improv_night", False)),
        "vortex": bool(value.get("vortex", False)),
    }


def _load_settings():
    try:
        settings = json.loads(CONFIG_FILE.read_text())
    except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _default_settings()
    if not isinstance(settings, dict):
        return _default_settings()
    try:
        physics_multiplier = float(settings.get("physics_multiplier", 1.0))
    except (TypeError, ValueError):
        physics_multiplier = DEFAULT_SETTINGS["physics_multiplier"]
    try:
        size_percent = float(settings.get("size_percent", DEFAULT_SETTINGS["size_percent"]))
    except (TypeError, ValueError):
        size_percent = DEFAULT_SETTINGS["size_percent"]
    return {
        "gravity": bool(settings.get("gravity", DEFAULT_SETTINGS["gravity"])),
        "physics_multiplier": max(0.1, min(5.0, physics_multiplier)),
        "size_percent": max(MIN_SIZE_PERCENT, min(MAX_SIZE_PERCENT, size_percent)),
        "collision": bool(settings.get("collision", DEFAULT_SETTINGS["collision"])),
        "experiments": _load_experiments(settings.get("experiments")),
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


class Afterimage(Gtk.Window):
    """A short-lived, non-interactive ghost of a moving Seedy."""

    def __init__(self, owner, pixbuf, x, y):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.owner = owner
        self.remaining = 0.36
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_sensitive(False)
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        self.set_app_paintable(True)
        screen = self.get_screen()
        rgba = screen.get_rgba_visual()
        if rgba is not None:
            self.set_visual(rgba)
        self.connect("draw", self._clear_background)
        self.add(Gtk.Image.new_from_pixbuf(pixbuf))
        self.set_opacity(0.48)
        self.show_all()
        self.move(round(x), round(y))

    @staticmethod
    def _clear_background(_widget, context):
        context.set_operator(1)  # CAIRO_OPERATOR_SOURCE
        context.set_source_rgba(0, 0, 0, 0)
        context.paint()
        context.set_operator(2)  # CAIRO_OPERATOR_OVER
        return False

    def tick(self, dt):
        self.remaining -= dt
        if self.remaining <= 0:
            self.destroy()
            return False
        self.set_opacity(max(0.0, 0.48 * self.remaining / 0.36))
        return True


class SeedyManager:
    """Own all pets in one GTK process and coordinate shared work."""

    def __init__(self):
        self.pets = []
        self.settings = _load_settings()
        self.settings_mtime = None
        self.next_settings_check = 0.0
        self.server = None
        self.socket_channel = None
        self.socket_source = None
        self.update_source = None
        self.shutting_down = False
        self.last = GLib.get_monotonic_time() / 1_000_000
        self.sprite_cache = {}
        self.afterimages = []
        self.afterimage_counts = {}
        self.party_timer = random.uniform(7.0, 12.0)
        self.dance_timer = random.uniform(8.0, 14.0)
        self.mitosis_timer = random.uniform(4.0, 7.0)
        self.quantum_shuffle_timer = random.uniform(8.0, 14.0)
        self.wind_timer = random.uniform(4.0, 7.0)
        self.wind_direction = random.choice((-1, 1))
        self.tag_timer = random.uniform(6.0, 10.0)
        self.tagger = None
        self.meteor_timer = random.uniform(6.0, 10.0)
        self.ufo_timer = random.uniform(8.0, 13.0)
        self.freeze_timer = random.uniform(9.0, 15.0)
        self.freeze_remaining = 0.0
        self.improv_timer = random.uniform(7.0, 12.0)
        self.effect_time = 0.0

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
        previous_experiments = self.settings["experiments"]
        self.settings = settings
        if not settings["experiments"]["afterimages"]:
            self.clear_afterimages()
        if (
            settings["experiments"]["party_mode"]
            and not previous_experiments["party_mode"]
        ):
            self.party_timer = random.uniform(7.0, 12.0)
        if (
            settings["experiments"]["dance_breaks"]
            and not previous_experiments["dance_breaks"]
        ):
            self.dance_timer = random.uniform(8.0, 14.0)
        if settings["experiments"]["mitosis"] and not previous_experiments["mitosis"]:
            self.mitosis_timer = random.uniform(4.0, 7.0)
        if (
            settings["experiments"]["quantum_shuffle"]
            and not previous_experiments["quantum_shuffle"]
        ):
            self.quantum_shuffle_timer = random.uniform(8.0, 14.0)
        if not settings["experiments"]["freeze_frame"]:
            self.freeze_remaining = 0.0
        for pet in tuple(self.pets):
            pet._apply_settings(settings)

    def refresh_settings(self, now):
        """Poll external settings writes at a low, UI-friendly cadence."""
        if now < self.next_settings_check:
            return
        self.next_settings_check = now + SETTINGS_REFRESH_INTERVAL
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

    def add_afterimage(self, pet):
        if self.afterimage_counts.get(pet, 0) >= MAX_AFTERIMAGES_PER_PET:
            return
        pixbuf = pet.image.get_pixbuf()
        if pixbuf is None:
            return
        self.afterimages.append(Afterimage(pet, pixbuf.copy(), pet.x, pet.y))
        self.afterimage_counts[pet] = self.afterimage_counts.get(pet, 0) + 1

    def clear_afterimages(self):
        for ghost in tuple(self.afterimages):
            ghost.destroy()
        self.afterimages.clear()
        self.afterimage_counts.clear()

    def _tick_afterimages(self, dt):
        active = []
        for ghost in self.afterimages:
            if ghost.tick(dt):
                active.append(ghost)
                continue
            count = self.afterimage_counts.get(ghost.owner, 1) - 1
            if count > 0:
                self.afterimage_counts[ghost.owner] = count
            else:
                self.afterimage_counts.pop(ghost.owner, None)
        self.afterimages = active

    @staticmethod
    def _is_dragged(pet):
        return pet.dragging and pet.did_drag

    def _start_dance_break(self):
        dance = random.choice(("cheer", "spin"))
        for pet in tuple(self.pets):
            if not self._is_dragged(pet):
                pet.start_dance(dance)

    def _shuffle_seedys(self):
        for pet in tuple(self.pets):
            if self._is_dragged(pet):
                continue
            pet.x = random.uniform(0, max(0, pet.screen_w - pet.width))
            pet.y = random.uniform(0, max(0, pet.play_bottom - pet.height))

    def _apply_social_behavior(self, dt):
        mode = self.settings["experiments"]["social_mode"]
        if mode == "off" or len(self.pets) < 2:
            return
        active = [pet for pet in self.pets if not self._is_dragged(pet)]
        if mode == "follow_leader":
            if not active:
                return
            leader = self.pets[0]
            leader_x = leader.x + leader.width / 2
            leader_y = leader.y + leader.height / 2
            for pet in active:
                if pet is leader:
                    continue
                dx = leader_x - (pet.x + pet.width / 2)
                dy = leader_y - (pet.y + pet.height / 2)
                distance = math.hypot(dx, dy)
                if distance > 90:
                    pull = min(720.0, distance * 2.0)
                    pet.vx += dx / distance * pull * dt
                    pet.vy += dy / distance * pull * dt
                    pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)
            return

        if len(active) < 2:
            return

        snapshots = [
            (pet, pet.x + pet.width / 2, pet.y + pet.height / 2, pet.vx, pet.vy)
            for pet in active
        ]
        radius_squared = SOCIAL_RADIUS * SOCIAL_RADIUS
        for pet, center_x, center_y, velocity_x, velocity_y in snapshots:
            count = 0
            total_x = total_y = total_vx = total_vy = 0.0
            separation_x = separation_y = 0.0
            for other, other_x, other_y, other_vx, other_vy in snapshots:
                if other is pet:
                    continue
                dx, dy = other_x - center_x, other_y - center_y
                distance_squared = dx * dx + dy * dy
                if distance_squared >= radius_squared:
                    continue
                count += 1
                total_x += other_x
                total_y += other_y
                total_vx += other_vx
                total_vy += other_vy
                separation_distance = max(30.0, math.sqrt(distance_squared))
                separation_x -= dx / separation_distance
                separation_y -= dy / separation_distance
            if not count:
                continue
            average_x = total_x / count
            average_y = total_y / count
            average_vx = total_vx / count
            average_vy = total_vy / count
            pet.vx += ((average_vx - velocity_x) * 1.1 + (average_x - center_x) * 0.8 + separation_x * 180.0) * dt
            pet.vy += ((average_vy - velocity_y) * 1.1 + (average_y - center_y) * 0.8 + separation_y * 180.0) * dt
            pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)

    def _apply_conga_line(self, dt):
        for index, pet in enumerate(self.pets[1:], start=1):
            if self._is_dragged(pet):
                continue
            leader = self.pets[index - 1]
            dx = leader.x - pet.x
            dy = leader.y - pet.y
            distance = math.hypot(dx, dy)
            if distance > 80:
                pull = min(620.0, distance * 2.2)
                pet.vx += dx / distance * pull * dt
                pet.vy += dy / distance * pull * dt
                pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)

    def _apply_tag_game(self, dt):
        active = [pet for pet in self.pets if not self._is_dragged(pet)]
        if len(active) < 2:
            return
        if self.tagger not in active:
            self.tagger = random.choice(active)
        tagger = self.tagger
        nearest = None
        nearest_distance = float("inf")
        for pet in active:
            if pet is tagger:
                continue
            dx = pet.x - tagger.x
            dy = pet.y - tagger.y
            distance = math.hypot(dx, dy)
            if distance < nearest_distance:
                nearest, nearest_distance = pet, distance
            if distance < 430:
                flee = min(900.0, (430.0 - distance) * 3.0)
                if distance < 1:
                    dx, dy, distance = 1.0, 0.0, 1.0
                pet.vx += dx / distance * flee * dt
                pet.vy += dy / distance * flee * dt
                pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)
        if nearest is not None and nearest_distance > 1:
            dx = nearest.x - tagger.x
            dy = nearest.y - tagger.y
            chase = min(960.0, nearest_distance * 2.5)
            tagger.vx += dx / nearest_distance * chase * dt
            tagger.vy += dy / nearest_distance * chase * dt
            tagger.vx, tagger.vy = tagger._clamp_velocity(tagger.vx, tagger.vy)

    def _apply_vortex(self, dt):
        for pet in self.pets:
            if self._is_dragged(pet):
                continue
            dx = pet.screen_w / 2 - (pet.x + pet.width / 2)
            dy = pet.play_bottom / 2 - (pet.y + pet.height / 2)
            distance = max(50.0, math.hypot(dx, dy))
            pet.vx += ((-dy / distance) * 320.0 + (dx / distance) * 90.0) * dt
            pet.vy += ((dx / distance) * 320.0 + (dy / distance) * 90.0) * dt
            pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)

    def _meteor_shower(self):
        for pet in self.pets:
            if self._is_dragged(pet):
                continue
            pet.vx += random.uniform(-260.0, 260.0)
            pet.vy += random.uniform(620.0, 920.0)
            pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)

    def _ufo_beam(self):
        candidates = [pet for pet in self.pets if not self._is_dragged(pet)]
        if not candidates:
            return
        pet = random.choice(candidates)
        pet.x = random.uniform(0, max(0, pet.screen_w - pet.width))
        pet.y = 0
        pet.vy = 0

    def _start_improv(self):
        emote = random.choice(("wave", "eat", "code", "cheer", "spin"))
        for pet in self.pets:
            if not self._is_dragged(pet):
                pet.start_dance(emote)

    @staticmethod
    def _pointer_position():
        try:
            display = Gdk.Display.get_default()
            pointer = display.get_default_seat().get_pointer()
            _screen, x, y = pointer.get_position()
            return x, y
        except (AttributeError, GLib.Error):
            return None

    def kill_all(self):
        self.shutting_down = True
        for pet in tuple(self.pets):
            pet.destroy()
        self.pets.clear()
        self.clear_afterimages()
        self.shutdown()

    def kill_all_except(self, survivor):
        for pet in tuple(self.pets):
            if pet is not survivor:
                pet.destroy()

    def tick(self):
        if self.shutting_down:
            return GLib.SOURCE_REMOVE
        now = GLib.get_monotonic_time() / 1_000_000
        self.refresh_settings(now)
        dt = min(0.033, max(0.0, now - self.last))
        self.last = now
        self.effect_time += dt
        experiments = self.settings["experiments"]
        pointer = self._pointer_position()
        if experiments["party_mode"]:
            self.party_timer -= dt
            if self.party_timer <= 0:
                self.detonate_all()
                self.party_timer = random.uniform(7.0, 12.0)
        if experiments["dance_breaks"]:
            self.dance_timer -= dt
            if self.dance_timer <= 0:
                self._start_dance_break()
                self.dance_timer = random.uniform(8.0, 14.0)
        if experiments["mitosis"]:
            self.mitosis_timer -= dt
            if self.mitosis_timer <= 0:
                if len(self.pets) < experiments["mitosis_cap"]:
                    self.spawn()
                self.mitosis_timer = random.uniform(4.0, 7.0)
        if experiments["quantum_shuffle"]:
            self.quantum_shuffle_timer -= dt
            if self.quantum_shuffle_timer <= 0:
                self._shuffle_seedys()
                self.quantum_shuffle_timer = random.uniform(8.0, 14.0)
        if experiments["wind_tunnel"]:
            self.wind_timer -= dt
            if self.wind_timer <= 0:
                self.wind_direction *= -1
                self.wind_timer = random.uniform(4.0, 7.0)
        if experiments["tag_game"]:
            self.tag_timer -= dt
            if self.tag_timer <= 0:
                self.tagger = None
                self.tag_timer = random.uniform(6.0, 10.0)
        if experiments["meteor_shower"]:
            self.meteor_timer -= dt
            if self.meteor_timer <= 0:
                self._meteor_shower()
                self.meteor_timer = random.uniform(6.0, 10.0)
        if experiments["ufo_beam"]:
            self.ufo_timer -= dt
            if self.ufo_timer <= 0:
                self._ufo_beam()
                self.ufo_timer = random.uniform(8.0, 13.0)
        if experiments["improv_night"]:
            self.improv_timer -= dt
            if self.improv_timer <= 0:
                self._start_improv()
                self.improv_timer = random.uniform(7.0, 12.0)
        if experiments["freeze_frame"]:
            if self.freeze_remaining > 0:
                self.freeze_remaining = max(0.0, self.freeze_remaining - dt)
            else:
                self.freeze_timer -= dt
                if self.freeze_timer <= 0:
                    self.freeze_remaining = 0.7
                    self.freeze_timer = random.uniform(9.0, 15.0)

        speed_scale = 1.8 if experiments["hyperdrive"] else 0.4 if experiments["bullet_time"] else 1.0
        physics_dt = (
            0.0
            if experiments["freeze_frame"] and self.freeze_remaining > 0
            else dt * speed_scale
        )
        self._apply_social_behavior(physics_dt)
        if experiments["conga_line"]:
            self._apply_conga_line(physics_dt)
        if experiments["tag_game"]:
            self._apply_tag_game(physics_dt)
        if experiments["vortex"]:
            self._apply_vortex(physics_dt)
        if experiments["wind_tunnel"]:
            for pet in self.pets:
                if not self._is_dragged(pet):
                    pet.vx += self.wind_direction * 240.0 * physics_dt
                    pet.vx, pet.vy = pet._clamp_velocity(pet.vx, pet.vy)
        for pet in tuple(self.pets):
            pet.tick(physics_dt, pointer, experiments)
        if physics_dt > 0 and (self.settings["collision"] or experiments["sumo_mode"]):
            self._apply_collisions()
        for pet in tuple(self.pets):
            move_x, move_y = pet.display_position(experiments)
            pet.move(move_x, move_y)
        self._tick_afterimages(physics_dt)
        return GLib.SOURCE_CONTINUE

    def _apply_collisions(self):
        # Pairwise checks are cheapest for small groups. At larger counts use
        # a uniform grid to avoid comparing pets that are far apart.
        strength = 320 if self.settings["experiments"]["sumo_mode"] else 120
        if len(self.pets) <= 24:
            for index, own in enumerate(self.pets):
                for other in self.pets[index + 1:]:
                    self._resolve_collision(own, other, strength)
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
                            self._resolve_collision(own, other, strength)

    @staticmethod
    def _resolve_collision(own, other, strength=120):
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
            own.vx += direction * strength
            other.vx -= direction * strength
            own.vx, own.vy = own._clamp_velocity(own.vx, own.vy)
            other.vx, other.vy = other._clamp_velocity(other.vx, other.vy)
        else:
            direction = 1 if dy >= 0 else -1
            own.y += direction * overlap_y * 0.5
            other.y -= direction * overlap_y * 0.5
            own.vy += direction * strength
            other.vy -= direction * strength
            own.vx, own.vy = own._clamp_velocity(own.vx, own.vy)
            other.vx, other.vy = other._clamp_velocity(other.vx, other.vy)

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
        self.clear_afterimages()
        try:
            SOCKET_PATH.unlink()
        except (FileNotFoundError, OSError):
            pass
        Gtk.main_quit()


class Seedy(Gtk.Window):
    @staticmethod
    def _cinnamon_bottom_panel_height():
        """Return Cinnamon's bottom panel height, or zero on other desktops."""
        try:
            schema_source = Gio.SettingsSchemaSource.get_default()
            schema = schema_source.lookup("org.cinnamon", True) if schema_source else None
            if schema is None:
                return 0
            settings = Gio.Settings.new_full(schema, None, None)
            bottom_panel_ids = set()
            for panel in settings.get_strv("panels-enabled"):
                parts = panel.split(":", 2)
                if len(parts) == 3 and parts[2].lower() == "bottom":
                    bottom_panel_ids.add(parts[0])
            for panel in settings.get_strv("panels-height"):
                parts = panel.split(":", 1)
                if len(parts) == 2 and parts[0] in bottom_panel_ids:
                    try:
                        return max(0, int(parts[1]))
                    except ValueError:
                        pass
        except (GLib.Error, TypeError, ValueError):
            pass
        return 0

    def __init__(self, manager, settings):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.manager = manager
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        # A DOCK window is placed in the panel/dock layer by Cinnamon, which
        # causes the desktop panel to cover the lower part of Seedy. Keep the
        # window borderless and above normal windows without classifying it as
        # panel content.
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)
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
        self.panel_height = self._cinnamon_bottom_panel_height()
        self.play_bottom = max(0, self.screen_h - self.panel_height)
        self.x = random.uniform(0, max(0, self.screen_w - self.width))
        self.y = random.uniform(0, max(0, self.play_bottom - self.height))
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
        self.look_dir = None  # LOOK_DEFS key while watching the pointer
        self.zoomies_timer = random.uniform(3.0, 6.0)
        self.afterimage_timer = 0.0
        self.bumblebee_timer = random.uniform(0.8, 1.8)
        self.portal_timer = random.uniform(5.0, 10.0)
        self.window_opacity = 1.0
        self.visual_phase = (id(self) % 97) / 97.0 * math.tau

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

        experiments_item = Gtk.MenuItem.new_with_label("Experiments...")
        experiments_item.connect("activate", self._on_experiments)
        menu.append(experiments_item)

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
                "experiments": settings["experiments"],
            }
            _save_settings(settings)
            self.manager.apply_settings(settings)
        dialog.destroy()

    @staticmethod
    def _experiment_description(content, text):
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_line_wrap(True)
        label.get_style_context().add_class("dim-label")
        content.pack_start(label, False, False, 0)

    @staticmethod
    def _experiment_section(content, title):
        label = Gtk.Label()
        label.set_markup(f"<b>{title}</b>")
        label.set_xalign(0)
        label.set_margin_top(7)
        content.pack_start(label, False, False, 0)

    def _on_experiments(self, _item):
        settings = _load_settings()
        experiments = settings["experiments"]
        dialog = Gtk.Dialog(
            title="Seedy experiments",
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.set_default_size(620, 760)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Apply", Gtk.ResponseType.OK)

        dialog_content = dialog.get_content_area()
        dialog_content.set_border_width(12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(500)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        scroll.add(content)
        dialog_content.pack_start(scroll, True, True, 0)

        intro = Gtk.Label(label="Experimental chaos for every current and future Seedy.")
        intro.set_xalign(0)
        intro.set_line_wrap(True)
        content.pack_start(intro, False, False, 0)

        extra_toggles = {}

        def add_extra_toggle(key, label, description):
            button = Gtk.CheckButton(label=label)
            button.set_active(experiments[key])
            content.pack_start(button, False, False, 0)
            self._experiment_description(content, description)
            extra_toggles[key] = button

        self._experiment_section(content, "Movement")
        zoomies = Gtk.CheckButton(label="Zoomies")
        zoomies.set_active(experiments["zoomies"])
        content.pack_start(zoomies, False, False, 0)
        self._experiment_description(content, "Idle Seedys periodically break into a small random hop and run.")

        mouse_label = Gtk.Label(label="Mouse force")
        mouse_label.set_xalign(0)
        content.pack_start(mouse_label, False, False, 0)
        mouse_force = Gtk.ComboBoxText()
        mouse_force.append("off", "Off")
        mouse_force.append("attract", "Attract")
        mouse_force.append("repel", "Repel")
        mouse_force.set_active_id(experiments["mouse_force"])
        content.pack_start(mouse_force, False, False, 0)
        self._experiment_description(content, "Pull Seedys toward the pointer or push nearby Seedys away from it.")

        afterimages = Gtk.CheckButton(label="Afterimages")
        afterimages.set_active(experiments["afterimages"])
        content.pack_start(afterimages, False, False, 0)
        self._experiment_description(content, "Fast-moving Seedys leave a short trail of fading sprite ghosts.")

        self._experiment_section(content, "Social")
        social_label = Gtk.Label(label="Social behavior")
        social_label.set_xalign(0)
        content.pack_start(social_label, False, False, 0)
        social_mode = Gtk.ComboBoxText()
        social_mode.append("off", "Off")
        social_mode.append("flock", "Flock")
        social_mode.append("follow_leader", "Follow leader")
        social_mode.set_active_id(experiments["social_mode"])
        content.pack_start(social_mode, False, False, 0)
        self._experiment_description(content, "Flock together, or follow the oldest active Seedy.")

        dance_breaks = Gtk.CheckButton(label="Dance breaks")
        dance_breaks.set_active(experiments["dance_breaks"])
        content.pack_start(dance_breaks, False, False, 0)
        self._experiment_description(content, "Seedys periodically break into a synchronized spin or cheer.")

        self._experiment_section(content, "World")
        screen_wrap = Gtk.CheckButton(label="Screen wrap")
        screen_wrap.set_active(experiments["screen_wrap"])
        content.pack_start(screen_wrap, False, False, 0)
        self._experiment_description(content, "Cross the left or right edge to reappear on the opposite side.")

        moon_jumps = Gtk.CheckButton(label="Moon jumps")
        moon_jumps.set_active(experiments["moon_jumps"])
        content.pack_start(moon_jumps, False, False, 0)
        self._experiment_description(content, "Use 35% gravity whenever Gravity is enabled.")

        bouncy_walls = Gtk.CheckButton(label="Bouncy walls")
        bouncy_walls.set_active(experiments["bouncy_walls"])
        content.pack_start(bouncy_walls, False, False, 0)
        self._experiment_description(content, "Make the floor, ceiling, and side walls springier. Screen wrap wins at side edges.")

        self._experiment_section(content, "Chaos")
        party_mode = Gtk.CheckButton(label="Party mode")
        party_mode.set_active(experiments["party_mode"])
        content.pack_start(party_mode, False, False, 0)
        self._experiment_description(content, "Every so often, all Seedys are launched in a random direction.")

        mitosis = Gtk.CheckButton(label="Mitosis")
        mitosis.set_active(experiments["mitosis"])
        content.pack_start(mitosis, False, False, 0)
        self._experiment_description(content, "Periodically spawn another Seedy until the population cap is reached.")
        cap_label = Gtk.Label(label="Mitosis population cap")
        cap_label.set_xalign(0)
        content.pack_start(cap_label, False, False, 0)
        cap_adjustment = Gtk.Adjustment(
            value=experiments["mitosis_cap"],
            lower=MIN_MITOSIS_CAP,
            upper=MAX_MITOSIS_CAP,
            step_increment=1,
            page_increment=5,
            page_size=0,
        )
        mitosis_cap = Gtk.SpinButton(adjustment=cap_adjustment, climb_rate=1, digits=0)
        mitosis_cap.set_numeric(True)
        content.pack_start(mitosis_cap, False, False, 0)

        quantum_shuffle = Gtk.CheckButton(label="Quantum shuffle")
        quantum_shuffle.set_active(experiments["quantum_shuffle"])
        content.pack_start(quantum_shuffle, False, False, 0)
        self._experiment_description(content, "Randomly relocate every non-dragged Seedy while preserving its velocity.")

        self._experiment_section(content, "Motion lab")
        add_extra_toggle("wind_tunnel", "Wind tunnel", "A changing crosswind pushes every Seedy across the screen.")
        add_extra_toggle("reverse_gravity", "Reverse gravity", "Gravity pulls upward and the ceiling becomes the launch pad.")
        add_extra_toggle("ice_rink", "Ice rink", "Seedys keep their horizontal momentum when they land.")
        add_extra_toggle("sticky_floor", "Sticky floor", "Landing rapidly drains sideways momentum. Sticky floor wins over Ice rink.")
        add_extra_toggle("bumblebee", "Bumblebee", "Each Seedy gets tiny, erratic flight impulses.")
        add_extra_toggle("hyperdrive", "Hyperdrive", "Run physics at 1.8× speed. Hyperdrive wins over Bullet time.")
        add_extra_toggle("bullet_time", "Bullet time", "Run physics at 0.4× speed for a cinematic slow-motion effect.")

        self._experiment_section(content, "Social lab")
        add_extra_toggle("conga_line", "Conga line", "Every Seedy follows the one spawned before it.")
        add_extra_toggle("tag_game", "Tag game", "One Seedy chases while the others flee; the tagger changes periodically.")
        add_extra_toggle("shy_seedys", "Shy Seedys", "Nearby Seedys gently scoot away from the mouse pointer.")
        add_extra_toggle("sumo_mode", "Sumo mode", "Collisions are enabled and deliver much stronger shoves.")

        self._experiment_section(content, "Visual lab")
        add_extra_toggle("wobble", "Wobble", "Seedys sway side to side as they move.")
        add_extra_toggle("ghost_mode", "Ghost mode", "Seedys become semi-transparent.")
        add_extra_toggle("tremor", "Tremor", "The whole cast jitters with a tiny chaotic screen shake.")

        self._experiment_section(content, "Event lab")
        add_extra_toggle("meteor_shower", "Meteor shower", "Periodic downward blasts send the whole cast raining from the sky.")
        add_extra_toggle("portal_hop", "Portal hop", "Individual Seedys occasionally blink to a new random spot.")
        add_extra_toggle("ufo_beam", "UFO beam", "A random Seedy is periodically lifted to the top of the screen.")
        add_extra_toggle("freeze_frame", "Freeze frame", "Brief, periodic time-stops freeze the simulation in place.")
        add_extra_toggle("improv_night", "Improv night", "Everyone periodically performs the same surprise emote.")
        add_extra_toggle("vortex", "Vortex", "A swirling force curves every Seedy around the screen center.")

        reset = Gtk.Button(label="Disable all experiments")

        def disable_all(_button):
            zoomies.set_active(False)
            mouse_force.set_active_id("off")
            party_mode.set_active(False)
            afterimages.set_active(False)
            social_mode.set_active_id("off")
            dance_breaks.set_active(False)
            screen_wrap.set_active(False)
            moon_jumps.set_active(False)
            bouncy_walls.set_active(False)
            mitosis.set_active(False)
            mitosis_cap.set_value(20)
            quantum_shuffle.set_active(False)
            for button in extra_toggles.values():
                button.set_active(False)

        reset.connect("clicked", disable_all)
        content.pack_start(reset, False, False, 4)

        dialog.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            settings["experiments"] = {
                "zoomies": zoomies.get_active(),
                "mouse_force": mouse_force.get_active_id() or "off",
                "party_mode": party_mode.get_active(),
                "afterimages": afterimages.get_active(),
                "social_mode": social_mode.get_active_id() or "off",
                "dance_breaks": dance_breaks.get_active(),
                "screen_wrap": screen_wrap.get_active(),
                "moon_jumps": moon_jumps.get_active(),
                "bouncy_walls": bouncy_walls.get_active(),
                "mitosis": mitosis.get_active(),
                "mitosis_cap": mitosis_cap.get_value_as_int(),
                "quantum_shuffle": quantum_shuffle.get_active(),
            }
            settings["experiments"].update(
                {key: button.get_active() for key, button in extra_toggles.items()}
            )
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
        if not settings["experiments"]["zoomies"]:
            self.zoomies_timer = random.uniform(3.0, 6.0)
        if not settings["experiments"]["afterimages"]:
            self.afterimage_timer = 0.0
        if not settings["experiments"]["bumblebee"]:
            self.bumblebee_timer = random.uniform(0.8, 1.8)
        if not settings["experiments"]["portal_hop"]:
            self.portal_timer = random.uniform(5.0, 10.0)

    def _set_size(self, size_percent):
        size_percent = max(MIN_SIZE_PERCENT, min(MAX_SIZE_PERCENT, float(size_percent)))
        if size_percent == self.size_percent:
            return
        # XFCE can keep a compositor shadow from the old mapped surface when a
        # transparent undecorated window is resized in place. Unmap it before
        # changing the allocation so the compositor can recreate the surface.
        was_visible = self.get_visible()
        if was_visible:
            self.hide()
        self.size_percent = size_percent
        self.width = max(1, round(WIDTH * size_percent / 100.0))
        self.height = max(1, round(HEIGHT * size_percent / 100.0))
        self.frames = self.manager.get_frames(self.width, self.height)
        self._apply_frame()
        self.x = min(max(0, self.x), max(0, self.screen_w - self.width))
        self.y = min(max(0, self.y), max(0, self.play_bottom - self.height))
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
        self.vx, self.vy = self._clamp_velocity(self.vx, self.vy)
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
        self.vx, self.vy = self._clamp_velocity(self.vx, self.vy)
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
            for name, (row, col, mirror, _angle) in LOOK_DEFS.items():
                cell = GdkPixbuf.Pixbuf.new(
                    sheet.get_colorspace(),
                    sheet.get_has_alpha(),
                    sheet.get_bits_per_sample(),
                    SHEET_FW,
                    SHEET_FH,
                )
                sheet.copy_area(col * SHEET_FW, row * SHEET_FH, SHEET_FW, SHEET_FH, cell, 0, 0)
                if mirror:
                    cell = cell.flip(True)
                frames[name] = [cell.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)]
            return frames

        # Static fallback: every anim is a single idle frame.
        source = GdkPixbuf.Pixbuf.new_from_file(str(idle_path))
        sprite = source.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
        return {name: [sprite] for name in (*ANIM_DEFS, *LOOK_DEFS)}

    def clear_background(self, _widget, context):
        context.set_operator(1)  # CAIRO_OPERATOR_SOURCE
        context.set_source_rgba(0, 0, 0, 0)
        context.paint()
        context.set_operator(2)  # CAIRO_OPERATOR_OVER
        return False

    def _clamp_velocity(self, vx, vy):
        return (
            max(-VELOCITY_LIMIT, min(VELOCITY_LIMIT, vx)),
            max(-VELOCITY_LIMIT, min(VELOCITY_LIMIT, vy)),
        )

    @staticmethod
    def _soften_throw_velocity(vx, vy):
        """Apply a smooth exponential soft cap while preserving throw direction."""
        speed = math.hypot(vx, vy)
        if speed <= VELOCITY_LIMIT:
            return vx, vy
        softened_speed = VELOCITY_LIMIT + THROW_SOFT_RANGE * -math.expm1(
            -(speed - VELOCITY_LIMIT) / THROW_SOFT_RANGE
        )
        scale = softened_speed / speed
        return vx * scale, vy * scale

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
        # Keep normal throws unchanged, then apply diminishing returns above the
        # old limit instead of hard-clamping deliberate drag-and-release throws.
        return self._soften_throw_velocity((x1 - x0) / dt, (y1 - y0) / dt)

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
            elif self.look_dir is not None:
                self._set_anim(self.look_dir, loop=True)
            else:
                self._set_anim("idle", loop=True)
            return

        # Airborne
        if not self.gravity_enabled:
            self._set_anim(self.look_dir or "idle", loop=True)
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

    def _update_look(self, pointer, on_floor, dragging):
        """Pick a head-turn pose toward the pointer while Seedy stands still."""
        still = (
            not dragging
            and math.hypot(self.vx, self.vy) < WALK_SPEED
            and (on_floor or not self.gravity_enabled)
        )
        if pointer is None or not still:
            self.look_dir = None
            return
        px, py = pointer
        # Pointer over Seedy itself: just look at the viewer.
        if self.x <= px <= self.x + self.width and self.y <= py <= self.y + self.height:
            self.look_dir = None
            return
        head_x = self.x + self.width / 2
        head_y = self.y + self.height * 0.4
        dx, dy = px - head_x, py - head_y
        radius = max(LOOK_RADIUS_MIN, self.width * LOOK_RADIUS_SCALE)
        if self.look_dir is not None:
            radius *= LOOK_EXIT_SCALE
        if math.hypot(dx, dy) > radius:
            self.look_dir = None
            return
        angle = math.degrees(math.atan2(dy, dx))

        def off_centre(name):
            return abs((angle - LOOK_DEFS[name][3] + 180.0) % 360.0 - 180.0)

        best = min(LOOK_DEFS, key=off_centre)
        if (
            self.look_dir is not None
            and off_centre(self.look_dir) <= 22.5 + LOOK_SECTOR_HYSTERESIS
        ):
            best = self.look_dir
        self.look_dir = best

    def _maybe_idle_special(self, dt, on_floor):
        if not on_floor or self.did_drag or self.look_dir is not None:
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

    def _apply_experiment_effects(self, dt, pointer, floor, experiments):
        """Apply global experiments without taking control away from a drag."""
        if self.dragging and self.did_drag:
            return

        if experiments["zoomies"]:
            self.zoomies_timer -= dt
            on_floor = self.y >= floor - 1.0 and self.vy >= -1.0
            if self.zoomies_timer <= 0 and on_floor and abs(self.vx) < WALK_SPEED:
                direction = random.choice((-1, 1))
                self.vx = direction * random.uniform(260.0, 440.0)
                self.vy = -random.uniform(350.0, 520.0)
                self.facing = direction
                self.cheer_on_land = False
                self.pending_one_shot = None
                self._set_anim("jump", loop=True, restart=True)
                self.zoomies_timer = random.uniform(3.0, 6.0)

        if experiments["bumblebee"]:
            self.bumblebee_timer -= dt
            if self.bumblebee_timer <= 0:
                self.vx += random.uniform(-240.0, 240.0)
                self.vy += random.uniform(-300.0, 180.0)
                self.vx, self.vy = self._clamp_velocity(self.vx, self.vy)
                self.bumblebee_timer = random.uniform(0.8, 1.8)

        if experiments["portal_hop"]:
            self.portal_timer -= dt
            if self.portal_timer <= 0:
                self.x = random.uniform(0, max(0, self.screen_w - self.width))
                self.y = random.uniform(0, max(0, self.play_bottom - self.height))
                self.portal_timer = random.uniform(5.0, 10.0)

        if pointer is None or (
            experiments["mouse_force"] == "off" and not experiments["shy_seedys"]
        ):
            return
        center_x = self.x + self.width / 2
        center_y = self.y + self.height / 2
        dx, dy = pointer[0] - center_x, pointer[1] - center_y
        distance = math.hypot(dx, dy)
        if distance >= MOUSE_FORCE_RADIUS:
            return
        if distance < 1.0:
            angle = (id(self) % 16) * math.tau / 16
            dx, dy, distance = math.cos(angle), math.sin(angle), 1.0
        direction = {
            "attract": 1.0,
            "repel": -1.0,
        }.get(experiments["mouse_force"], 0.0)
        strength = MOUSE_FORCE_STRENGTH * (1.0 - distance / MOUSE_FORCE_RADIUS)
        self.vx += direction * dx / distance * strength * dt
        self.vy += direction * dy / distance * strength * dt
        if experiments["shy_seedys"]:
            self.vx -= dx / distance * strength * 0.34 * dt
            self.vy -= dy / distance * strength * 0.34 * dt
        self.vx, self.vy = self._clamp_velocity(self.vx, self.vy)

    def display_position(self, experiments):
        """Return a visual-only offset for the Wobble and Tremor experiments."""
        effect_time = self.manager.effect_time
        offset_x = offset_y = 0.0
        if experiments["wobble"]:
            offset_x += math.sin(effect_time * 11.0 + self.visual_phase) * 6.0
            offset_y += math.cos(effect_time * 7.0 + self.visual_phase) * 2.0
        if experiments["tremor"]:
            offset_x += math.sin(effect_time * 37.0 + self.visual_phase) * 3.0
            offset_y += math.cos(effect_time * 43.0 + self.visual_phase) * 3.0
        return round(self.x + offset_x), round(self.y + offset_y)

    def _update_visual_effects(self, experiments):
        opacity = 0.48 if experiments["ghost_mode"] else 1.0
        if opacity != self.window_opacity:
            self.window_opacity = opacity
            self.set_opacity(opacity)

    def start_dance(self, dance):
        if self.dragging and self.did_drag:
            return
        self.pending_one_shot = None
        self.cheer_on_land = False
        self._start_one_shot(dance)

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
            self.y = min(
                max(0, event.y_root - self.drag_dy),
                max(0, self.play_bottom - self.height),
            )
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

    def tick(self, dt, pointer=None, experiments=None):
        max_x = max(0, self.screen_w - self.width)
        floor = max(0, self.play_bottom - self.height)
        impact_speed = 0.0
        if experiments is None:
            experiments = self.manager.settings["experiments"]

        # Only freeze physics once the pointer has actually started dragging.
        if not (self.dragging and self.did_drag):
            self._apply_experiment_effects(dt, pointer, floor, experiments)
            modifier = self.physics_modifier
            if self.gravity_enabled:
                gravity_scale = 0.35 if experiments["moon_jumps"] else 1.0
                gravity_direction = -1.0 if experiments["reverse_gravity"] else 1.0
                self.vy += 1350 * gravity_scale * gravity_direction * modifier * dt
            self.x += self.vx * modifier * dt
            self.y += self.vy * modifier * dt
            if self.x < 0:
                if experiments["screen_wrap"]:
                    self.x = max(0, self.screen_w - self.width)
                else:
                    wall_bounce = 1.08 if experiments["bouncy_walls"] else 0.8
                    self.x, self.vx = 0, abs(self.vx) * wall_bounce
                    self.facing = 1
            elif self.x > max_x:
                if experiments["screen_wrap"]:
                    self.x = 0
                else:
                    wall_bounce = 1.08 if experiments["bouncy_walls"] else 0.8
                    self.x, self.vx = max_x, -abs(self.vx) * wall_bounce
                    self.facing = -1
            if self.y < 0:
                ceiling_bounce = 0.95 if experiments["bouncy_walls"] else 0.7
                self.y, self.vy = 0, abs(self.vy) * ceiling_bounce
            elif self.y > floor:
                impact_speed = abs(self.vy)
                self.y = floor
                floor_bounce = 0.85 if experiments["bouncy_walls"] else 0.58
                self.vy = -abs(self.vy) * floor_bounce
                if experiments["sticky_floor"]:
                    self.vx *= 0.45
                elif experiments["ice_rink"]:
                    self.vx *= 0.995
                else:
                    self.vx *= 0.96 if experiments["bouncy_walls"] else 0.9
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
        self._update_look(pointer, on_floor, dragging)
        self._maybe_idle_special(dt, on_floor and not dragging)
        self._pick_anim(on_floor, impact_speed)
        if self.anim is None:
            # One-shot ended; pick locomotion immediately.
            self._pick_anim(on_floor, 0.0)
        # Hold grab pose while dragged; don't advance mid-air frames under the cursor.
        if self.anim is not None and not dragging:
            self._advance_anim(dt)
        if (
            experiments["afterimages"]
            and not dragging
            and math.hypot(self.vx, self.vy) >= 260.0
        ):
            self.afterimage_timer -= dt
            if self.afterimage_timer <= 0:
                self.manager.add_afterimage(self)
                self.afterimage_timer = 0.09
        else:
            self.afterimage_timer = 0.0
        self._update_visual_effects(experiments)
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
